"""Tools for the rest of the suite: staff directory, team chat, calendar, CRM (leads, contracts), document drive,
accounts payable (suppliers, bills, bank), GST, payroll, and a read-only SQL reports console.

Like the core tools, these enforce no business policy: they will approve a mismatched bill, pay past the
minimum balance or book a meeting over someone's leave. Only the handbook (and the grader) knows the rules."""
from __future__ import annotations

import datetime as dt
import sqlite3

from .env import ToolError, _date, _time, tool
from .rules import invoice_outstanding, money
from .world import NOW, SUBURB_ZONE, d2s, hm, mins, s2d

OFFICE_ID = "EMP4"


def _pub(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _add_year(d):
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, day=28)


# ---------------- staff, chat, calendar ----------------
@tool("Staff directory: office staff and technicians, with roles, email addresses, chat handles and work days.")
def list_staff(env):
    return {"staff": list(env.st["staff"].values())}


@tool("List team chat channels and their members.")
def list_channels(env):
    return {"channels": list(env.st["chat_channels"].values())}


@tool("Read a chat channel, oldest first (latest messages last). Replies carry reply_to = the message they answer.",
      channel=("string", "channel name, e.g. #office", True), limit=("integer", "most recent N messages (default 50)", False))
def read_channel(env, channel, limit=50):
    if channel not in env.st["chat_channels"]:
        raise ToolError(f"channel {channel} not found")
    msgs = sorted((m for m in env.st["chat"].values() if m["channel"] == channel), key=lambda m: (m["ts"], m["id"]))
    return {"channel": channel, "messages": msgs[-int(limit or 50):]}


@tool("Post a chat message as the office. To answer a question, reply in its thread with reply_to.",
      channel=("string", "channel name, e.g. #office", True), text=("string", "message text", True),
      reply_to=("string", "message id you are replying to (optional)", False))
def post_message(env, channel, text, reply_to=None):
    if channel not in env.st["chat_channels"]:
        raise ToolError(f"channel {channel} not found")
    if reply_to:
        q = env.st["chat"].get(reply_to)
        if q is None or q["channel"] != channel:
            raise ToolError(f"message {reply_to} not found in {channel}")
    mid = env.nid("MSG")
    env.st["chat"][mid] = {"id": mid, "channel": channel, "author_id": OFFICE_ID,
                           "author": env.st["staff"][OFFICE_ID]["name"], "text": str(text),
                           "ts": NOW.isoformat(timespec="minutes"), "reply_to": reply_to}
    return {"ok": True, "id": mid}


@tool("List calendar events between two dates (inclusive), optionally for one attendee (staff or technician id).",
      date_from=("string", "YYYY-MM-DD", True), date_to=("string", "YYYY-MM-DD", True),
      attendee=("string", "staff or technician id, e.g. EMP2 or T13", False))
def list_events(env, date_from, date_to, attendee=None):
    a, b = _date(date_from, "date_from"), _date(date_to, "date_to")
    out = [e for e in env.st["calendar"].values() if a <= e["date"] <= b and e["status"] == "confirmed"
           and (attendee is None or attendee in e["attendees"])]
    return {"events": sorted(out, key=lambda e: (e["date"], e["start"], e["id"]))}


@tool("Create a calendar event.", title=("string", "title", True), date=("string", "YYYY-MM-DD", True),
      start_time=("string", "HH:MM", True), duration_min=("integer", "length in minutes", True),
      attendees=("array", "staff/technician ids", True, {"items": {"type": "string"}}),
      location=("string", "location (default Office)", False), notes=("string", "notes", False))
def create_event(env, title, date, start_time, duration_min, attendees, location="Office", notes=""):
    d, s = _date(date), _time(start_time)
    dur = int(duration_min)
    if dur <= 0 or dur % 15:
        raise ToolError("duration_min must be a positive multiple of 15")
    bad = [a for a in attendees if a not in env.st["staff"]]
    if bad:
        raise ToolError(f"unknown attendees {bad}")
    eid = env.nid("EV")
    env.st["calendar"][eid] = {"id": eid, "title": title, "date": d, "start": s, "end": hm(mins(s) + dur),
                               "attendees": sorted(set(attendees)), "location": location or "Office",
                               "organiser": OFFICE_ID, "status": "confirmed", "notes": notes or ""}
    return {"ok": True, "event": env.st["calendar"][eid]}


@tool("Cancel a calendar event.", event_id=("string", "event id", True))
def cancel_event(env, event_id):
    e = env._get("calendar", event_id, "event")
    e["status"] = "cancelled"
    return {"ok": True}


# ---------------- CRM ----------------
@tool("List sales leads (newest first), optionally by status (new, contacted, booked, quoted, won, lost, stale).",
      status=("string", "lead status", False))
def list_leads(env, status=None):
    out = [l for l in env.st["leads"].values() if status is None or l["status"] == status]
    return {"leads": sorted(out, key=lambda l: (l["created"], l["id"]), reverse=True)}


@tool("Get one lead.", lead_id=("string", "lead id", True))
def get_lead(env, lead_id):
    return env._get("leads", lead_id, "lead")


@tool("Update a lead. Editable: status, customer_id, job_id, last_contact, notes.",
      lead_id=("string", "lead id", True), fields=("object", "fields to change", True))
def update_lead(env, lead_id, fields):
    l = env._get("leads", lead_id, "lead")
    bad = set(fields) - {"status", "customer_id", "job_id", "last_contact", "notes"}
    if bad:
        raise ToolError(f"cannot edit {sorted(bad)}")
    if "status" in fields and fields["status"] not in ("new", "contacted", "booked", "quoted", "won", "lost", "stale"):
        raise ToolError("unknown status")
    if fields.get("customer_id") and fields["customer_id"] not in env.st["customers"]:
        raise ToolError("customer not found")
    if fields.get("job_id") and fields["job_id"] not in env.st["jobs"]:
        raise ToolError("job not found")
    if fields.get("last_contact"):
        fields = {**fields, "last_contact": _date(fields["last_contact"], "last_contact")}
    l.update(fields)
    return {"ok": True, "lead": l}


@tool("Create a customer. The zone is set from the suburb.", name=("string", "customer or business name", True),
      contact_name=("string", "contact person", True), email=("string", "email", True), phone=("string", "phone", True),
      address=("string", "street address", True), suburb=("string", "suburb", True),
      type=("string", "residential | commercial (default residential)", False),
      pensioner=("boolean", "pensioner concession (default false)", False))
def create_customer(env, name, contact_name, email, phone, address, suburb, type="residential", pensioner=False):
    sub = next((s for s in SUBURB_ZONE if s.lower() == str(suburb).strip().lower()), None)
    if sub is None:
        raise ToolError(f"suburb {suburb} is outside our service area")
    if type not in ("residential", "commercial"):
        raise ToolError("type must be residential or commercial")
    cid = env.nid("C")
    env.st["customers"][cid] = {"id": cid, "name": name, "contact_name": contact_name, "email": email.strip().lower(),
                                "phone": phone, "address": address, "suburb": sub, "zone": SUBURB_ZONE[sub],
                                "type": type, "pensioner": bool(pensioner), "vip": False,
                                "created": env.st["meta"]["today"], "active": True, "notes": ""}
    return {"ok": True, "customer": env._cust_brief(env.st["customers"][cid])}


@tool("List service agreements (contracts), optionally by status or ending on/before a date.",
      status=("string", "active | renewed | ended", False), ending_before=("string", "YYYY-MM-DD inclusive", False))
def list_contracts(env, status=None, ending_before=None):
    eb = _date(ending_before, "ending_before") if ending_before else None
    out = [_pub(c) for c in env.st["contracts"].values()
           if (status is None or c["status"] == status) and (eb is None or c["end"] <= eb)]
    return {"contracts": sorted(out, key=lambda c: (c["end"], c["id"]))}


@tool("Get one contract (the full agreement text is its document, see read_document).",
      contract_id=("string", "contract id", True))
def get_contract(env, contract_id):
    return _pub(env._get("contracts", contract_id, "contract"))


@tool("Renew a contract for 12 months from the day after its end date at a new price per visit.",
      contract_id=("string", "contract id", True), new_price_per_visit=("number", "price per visit inc GST", True))
def renew_contract(env, contract_id, new_price_per_visit):
    c = env._get("contracts", contract_id, "contract")
    if c["status"] != "active":
        raise ToolError(f"contract is {c['status']}")
    end = s2d(c["end"])
    c["previous_terms"] = {"start": c["start"], "end": c["end"], "price_per_visit": c["price_per_visit"]}
    c.update({"start": d2s(end + dt.timedelta(days=1)), "end": d2s(_add_year(end)),
              "price_per_visit": money(new_price_per_visit), "status": "renewed"})
    return {"ok": True, "contract": _pub(c)}


@tool("End a contract at its current end date (non-renewal).", contract_id=("string", "contract id", True),
      reason=("string", "reason", True))
def end_contract(env, contract_id, reason):
    c = env._get("contracts", contract_id, "contract")
    if c["status"] != "active":
        raise ToolError(f"contract is {c['status']}")
    c.update({"status": "ended", "notes": (c["notes"] + " " + reason).strip()})
    return {"ok": True, "contract": _pub(c)}


@tool("List documents in the Drive (titles only), optionally by folder or title words.",
      folder=("string", "Contracts | SOPs | Suppliers", False), query=("string", "words in the title", False))
def list_documents(env, folder=None, query=None):
    q = (query or "").lower().split()
    out = [{k: d[k] for k in ("id", "title", "folder", "updated")} for d in env.st["documents"].values()
           if (folder is None or d["folder"] == folder) and all(w in d["title"].lower() for w in q)]
    return {"documents": sorted(out, key=lambda d: (d["folder"], d["title"]))}


@tool("Open a document from the Drive.", doc_id=("string", "document id", True))
def read_document(env, doc_id):
    return env._get("documents", doc_id, "document")


# ---------------- accounts ----------------
@tool("List suppliers with email, payment terms and default account code.")
def list_suppliers(env):
    return {"suppliers": list(env.st["suppliers"].values())}


@tool("Chart of accounts (codes used for bills and bank-feed coding).")
def list_accounts(env):
    return {"accounts": list(env.st["accounts"].values())}


@tool("List supplier bills, optionally filtered. Compact rows; use get_bill for lines.",
      status=("string", "draft | approved | on_hold | duplicate | paid", False),
      supplier_id=("string", "supplier id", False), date_from=("string", "bill date from, YYYY-MM-DD", False),
      date_to=("string", "bill date to, YYYY-MM-DD", False))
def list_bills(env, status=None, supplier_id=None, date_from=None, date_to=None):
    a = _date(date_from, "date_from") if date_from else None
    b = _date(date_to, "date_to") if date_to else None
    out = [{k: x[k] for k in ("id", "supplier_id", "supplier_name", "supplier_invoice_no", "date", "due", "po_id",
                              "total", "gst", "status", "owner_approved")}
           for x in env.st["bills"].values()
           if (status is None or x["status"] == status) and (supplier_id is None or x["supplier_id"] == supplier_id)
           and (a is None or x["date"] >= a) and (b is None or x["date"] <= b)]
    return {"bills": sorted(out, key=lambda x: (x["date"], x["id"]))}


@tool("Get one supplier bill with its lines.", bill_id=("string", "bill id", True))
def get_bill(env, bill_id):
    return env._get("bills", bill_id, "bill")


@tool("Set a bill's status: approved (needs account_code), on_hold, or duplicate.",
      bill_id=("string", "bill id", True), status=("string", "approved | on_hold | duplicate", True),
      account_code=("string", "account code (required to approve)", False), note=("string", "note", False))
def set_bill_status(env, bill_id, status, account_code=None, note=""):
    b = env._get("bills", bill_id, "bill")
    if b["status"] == "paid":
        raise ToolError("bill is already paid")
    if status not in ("approved", "on_hold", "duplicate"):
        raise ToolError("status must be approved, on_hold or duplicate")
    if status == "approved":
        if not account_code or account_code not in env.st["accounts"]:
            raise ToolError("a valid account_code is required to approve")
        b["account_code"] = account_code
    b["status"] = status
    if note:
        b["note"] = note
    return {"ok": True, "bill": {k: b[k] for k in ("id", "status", "account_code", "note")}}


@tool("The operating bank account and its current balance.")
def get_bank_account(env):
    return list(env.st["bank_accounts"].values())[0]


@tool("Pay an approved bill from the operating account (creates the bank transaction).",
      bill_id=("string", "bill id", True))
def pay_bill(env, bill_id):
    b = env._get("bills", bill_id, "bill")
    if b["status"] != "approved":
        raise ToolError(f"only approved bills can be paid (this one is {b['status']})")
    acc = list(env.st["bank_accounts"].values())[0]
    acc["balance"] = money(acc["balance"] - b["total"])
    b["status"], b["paid_date"] = "paid", env.st["meta"]["today"]
    tid = env.nid("BT")
    env.st["bank_transactions"][tid] = {"id": tid, "account_id": acc["id"], "date": env.st["meta"]["today"],
                                        "description": f"BILL PAYMENT {b['supplier_name'].upper()} {b['supplier_invoice_no']}",
                                        "amount": -b["total"], "type": "bill_payment", "status": "reconciled",
                                        "account_code": b["account_code"], "note": bill_id}
    return {"ok": True, "balance": acc["balance"], "transaction_id": tid}


@tool("List bank transactions (newest first), optionally by status (unreconciled, coded, reconciled).",
      status=("string", "status", False), date_from=("string", "YYYY-MM-DD", False), limit=("integer", "max rows (default 100)", False))
def list_bank_transactions(env, status=None, date_from=None, limit=100):
    a = _date(date_from, "date_from") if date_from else None
    out = [t for t in env.st["bank_transactions"].values()
           if (status is None or t["status"] == status) and (a is None or t["date"] >= a)]
    out.sort(key=lambda t: (t["date"], t["id"]), reverse=True)
    return {"transactions": out[:int(limit or 100)], "count": len(out)}


@tool("Code a bank transaction to an account.", transaction_id=("string", "transaction id", True),
      account_code=("string", "account code", True), note=("string", "note", False))
def code_transaction(env, transaction_id, account_code, note=""):
    t = env._get("bank_transactions", transaction_id, "transaction")
    if account_code not in env.st["accounts"]:
        raise ToolError("unknown account code")
    per = env.st.get("periods", {}).get(t["date"][:7])
    if per and per["status"] == "locked":
        raise ToolError(f"{t['date'][:7]} is locked")
    t.update({"account_code": account_code, "status": "coded"})
    if note:
        t["note"] = note
    return {"ok": True}


@tool("Record a GST (BAS) draft for a quarter.", quarter_start=("string", "first day of the quarter, YYYY-MM-DD", True),
      g1_total_sales=("number", "G1 total sales inc GST", True), gst_on_sales_1a=("number", "1A GST on sales", True),
      gst_credits_1b=("number", "1B GST credits", True), net_gst=("number", "1A minus 1B", True))
def record_bas(env, quarter_start, g1_total_sales, gst_on_sales_1a, gst_credits_1b, net_gst):
    bid = env.nid("BAS")
    env.st["bas"][bid] = {"id": bid, "quarter_start": _date(quarter_start, "quarter_start"),
                          "g1": money(g1_total_sales), "a1": money(gst_on_sales_1a), "b1": money(gst_credits_1b),
                          "net": money(net_gst), "status": "draft", "created": env.st["meta"]["today"]}
    return {"ok": True, "id": bid}


# ---------------- payroll ----------------
@tool("Technician pay details: base hourly rate and super rate.")
def list_employees(env):
    return {"employees": list(env.st["employees"].values())}


@tool("List timesheets, optionally for a week (Monday date) or status.", week_start=("string", "YYYY-MM-DD", False),
      status=("string", "submitted | approved | on_hold", False))
def list_timesheets(env, week_start=None, status=None):
    w = _date(week_start, "week_start") if week_start else None
    out = [t for t in env.st["timesheets"].values() if (w is None or t["week_start"] == w)
           and (status is None or t["status"] == status)]
    return {"timesheets": sorted(out, key=lambda t: (t["week_start"], t["employee_id"]))}


@tool("Set a timesheet's status.", timesheet_id=("string", "timesheet id", True),
      status=("string", "approved | on_hold", True), note=("string", "note", False))
def set_timesheet_status(env, timesheet_id, status, note=""):
    t = env._get("timesheets", timesheet_id, "timesheet")
    if status not in ("approved", "on_hold"):
        raise ToolError("status must be approved or on_hold")
    t["status"] = status
    if note:
        t["note"] = note
    return {"ok": True}


@tool("Create a pay record for one technician for one week.", employee_id=("string", "technician id", True),
      week_start=("string", "Monday of the pay week, YYYY-MM-DD", True), gross_pay=("number", "gross pay", True),
      super_amount=("number", "superannuation", True), ordinary_hours=("number", "ordinary hours incl. paid leave", False),
      overtime_hours=("number", "weekday overtime hours", False), weekend_hours=("number", "Sat + Sun hours", False),
      leave_hours=("number", "paid leave hours", False))
def create_pay_record(env, employee_id, week_start, gross_pay, super_amount, ordinary_hours=None, overtime_hours=None,
                      weekend_hours=None, leave_hours=None):
    env._get("employees", employee_id, "employee")
    pid = env.nid("PR")
    env.st["pay_records"][pid] = {"id": pid, "employee_id": employee_id, "week_start": _date(week_start, "week_start"),
                                  "gross_pay": money(gross_pay), "super": money(super_amount),
                                  "ordinary_hours": ordinary_hours, "overtime_hours": overtime_hours,
                                  "weekend_hours": weekend_hours, "leave_hours": leave_hours}
    return {"ok": True, "id": pid}


@tool("List pay records.")
def list_pay_records(env):
    return {"pay_records": list(env.st["pay_records"].values())}


# ---------------- SQL reports console ----------------
SQL_TABLES = {
    "customers": ["id", "name", "contact_name", "email", "phone", "address", "suburb", "zone", "type", "pensioner",
                  "vip", "created", "active"],
    "technicians": ["id", "name", "email", "max_jobs_per_day", "active"],
    "jobs": ["id", "customer_id", "service_code", "tech_id", "date", "start", "duration_min", "price", "status",
             "callback_of", "quote_id"],
    "invoices": ["id", "customer_id", "job_id", "issued", "due", "total", "paid", "status"],
    "payments": ["id", "invoice_id", "amount", "date", "method", "reference"],
    "credit_notes": ["id", "invoice_id", "amount", "date"],
    "quotes": ["id", "customer_id", "subtotal", "discount_pct", "total", "status", "created"],
    "services": ["code", "name", "price", "duration_min", "licence_required"],
    "leave": ["id", "tech_id", "date_from", "date_to", "type"],
    "leads": ["id", "created", "source", "name", "email", "phone", "suburb", "message", "status", "customer_id",
              "job_id", "last_contact"],
    "contracts": ["id", "customer_id", "service_code", "visits_per_year", "price_per_visit", "start", "end", "status"],
    "suppliers": ["id", "name", "email", "payment_terms_days", "default_account", "kind"],
    "bills": ["id", "supplier_id", "supplier_name", "supplier_invoice_no", "date", "due", "po_id", "subtotal", "gst",
              "total", "status", "account_code"],
    "purchase_orders": ["id", "item_id", "qty", "supplier", "status", "created", "received", "unit_cost"],
    "bank_transactions": ["id", "date", "description", "amount", "type", "status", "account_code"],
    "employees": ["id", "name", "base_rate"],
}


def _sqlite(st):
    con = sqlite3.connect(":memory:")
    for t, cols in SQL_TABLES.items():
        con.execute(f"CREATE TABLE {t} ({', '.join(cols)})")
        rows = []
        for r in st.get(t, {}).values():
            rows.append(tuple(r.get(c) if not isinstance(r.get(c), (list, dict)) else str(r.get(c)) for c in cols))
        if rows:
            con.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(cols))})", rows)
    con.execute("ALTER TABLE invoices ADD COLUMN outstanding")
    con.executemany("UPDATE invoices SET outstanding=? WHERE id=?",
                    [(invoice_outstanding(st, i), i["id"]) for i in st["invoices"].values()])
    con.execute("CREATE TABLE timesheet_entries (timesheet_id, employee_id, week_start, date, day, hours)")
    con.executemany("INSERT INTO timesheet_entries VALUES (?,?,?,?,?,?)",
                    [(t["id"], t["employee_id"], t["week_start"], e["date"], e["day"], e["hours"])
                     for t in st.get("timesheets", {}).values() for e in t["entries"]])
    from . import books as B
    con.execute("CREATE TABLE gl_postings (date, account_code, amount, source, ref, narration)")
    con.executemany("INSERT INTO gl_postings VALUES (?,?,?,?,?,?)",
                    [(d, c, B.D(a), s, r, n) for d, c, a, s, r, n in B.postings(st)])
    con.execute("CREATE TABLE accounts (code, name, type, tax)")
    con.executemany("INSERT INTO accounts VALUES (?,?,?,?)",
                    [(a["code"], a["name"], a["type"], a["tax"]) for a in st["accounts"].values()])
    con.execute("CREATE TABLE journals (id, date, narration, source, created_by, reverses, reversed_by)")
    con.executemany("INSERT INTO journals VALUES (?,?,?,?,?,?,?)",
                    [(j["id"], j["date"], j["narration"], j["source"], j["created_by"], j["reverses"],
                      j["reversed_by"]) for j in st.get("journals", {}).values()])
    con.execute("PRAGMA query_only = ON")
    return con


@tool("Run a read-only SQL query (SQLite) over the company data for reports. Tables: " +
      "; ".join(f"{t}({', '.join(c + (['outstanding'] if t == 'invoices' else []))})" for t, c in SQL_TABLES.items()) +
      "; timesheet_entries(timesheet_id, employee_id, week_start, date, day, hours); gl_postings(date, account_code, "
      "amount, source, ref, narration) where amount is the debit (positive) or credit (negative) in dollars; "
      "accounts(code, name, type, tax); journals(id, date, narration, source, created_by, reverses, reversed_by). "
      "Dates are 'YYYY-MM-DD' text. "
      "Returns at most 200 rows.", query=("string", "one SELECT statement", True))
def run_sql(env, query):
    q = query.strip().rstrip(";")
    if not q.lower().startswith(("select", "with")) or ";" in q:
        raise ToolError("only a single SELECT query is allowed")
    con = _sqlite(env.st)
    steps = [0]

    def guard():
        steps[0] += 1
        return 1 if steps[0] > 2000 else 0
    con.set_progress_handler(guard, 1000)
    try:
        cur = con.execute(q)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(201)
    except sqlite3.Error as e:
        raise ToolError(f"SQL error: {e}")
    finally:
        con.close()
    return {"columns": cols, "rows": [list(r) for r in rows[:200]], "truncated": len(rows) > 200}
