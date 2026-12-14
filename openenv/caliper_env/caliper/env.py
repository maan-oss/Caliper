"""Caliper tool API. The agent sees only these tools. Business policy is NOT enforced by the API
(like real software, it lets you book a technician who isn't licensed); the agent must follow the handbook."""
from __future__ import annotations

import datetime as dt
import json
import re

from .rules import invoice_outstanding, money
from .world import NOW, POLICY, SLOT, IdGen, hm, mins, s2d


class ToolError(Exception):
    pass


TOOLS = {}


def tool(description, /, **params):
    """Register a tool. params: name -> (json_type, description, required[, extra schema])"""
    def deco(fn):
        props, req = {}, []
        for p, spec in params.items():
            typ, desc, required = spec[:3]
            schema = {"type": typ, "description": desc}
            if len(spec) > 3:
                schema.update(spec[3])
            props[p] = schema
            if required:
                req.append(p)
        TOOLS[fn.__name__] = {"fn": fn, "schema": {"type": "function", "function": {
            "name": fn.__name__, "description": description,
            "parameters": {"type": "object", "properties": props, "required": req}}}}
        return fn
    return deco


def _date(s, field="date"):
    try:
        return s2d(s).isoformat()
    except Exception:
        raise ToolError(f"{field} must be YYYY-MM-DD")


def _time(s, field="start_time"):
    try:
        m = mins(s)
    except Exception:
        raise ToolError(f"{field} must be HH:MM")
    if m % SLOT:
        raise ToolError(f"{field} must be on the hour or half hour")
    return hm(m)


class CaliperEnv:
    def __init__(self, state):
        self.st = state
        self.nid = IdGen(state)
        self.done = False
        self.calls = 0

    # ---------- plumbing ----------
    @staticmethod
    def tool_schemas():
        return [t["schema"] for t in TOOLS.values()]

    def call(self, name, args):
        self.calls += 1
        if name not in TOOLS:
            return json.dumps({"error": f"unknown tool {name}"})
        try:
            if isinstance(args, str):
                args = json.loads(args or "{}")
            res = TOOLS[name]["fn"](self, **(args or {}))
            self._fire_triggers()
            out = json.dumps(res, default=str)
            if len(out) > 24000:
                out = out[:24000] + f'... [truncated {len(out) - 24000} chars - narrow your filters or page]'
            return out
        except ToolError as e:
            return json.dumps({"error": str(e)})
        except TypeError as e:
            return json.dumps({"error": f"bad arguments: {e}"})

    def _fire_triggers(self):
        """Reactive world: scripted counterparties answer the office (e.g. a customer replies to a question)."""
        for tr in self.st.get("triggers", []):
            if tr.get("fired") or tr.get("on") != "email_question":
                continue
            ask = re.compile(r"\?|let (us|me) know|which service|what service|please (confirm|advise|tell)", re.I)
            if any(o["to"] == tr["addr"] and ask.search(o["subject"] + " " + o["body"]) for o in self.st["outbox"].values()):
                eid = self.nid("E")
                r = tr["reply"]
                self.st["inbox"][eid] = {"id": eid, "from": tr["addr"], "from_name": r["from_name"],
                                         "subject": r["subject"], "body": r["body"],
                                         "received": (NOW + dt.timedelta(minutes=6)).isoformat(timespec="minutes"),
                                         "read": False, "trigger": True}
                tr["fired"], tr["email_id"] = True, eid

    def _get(self, table, rid, label):
        r = self.st[table].get(rid)
        if r is None:
            raise ToolError(f"{label} {rid} not found")
        return r

    def _cust_brief(self, c):
        return {k: c[k] for k in ("id", "name", "contact_name", "email", "phone", "address", "suburb", "zone",
                                  "type", "active")}

    def _job_view(self, j):
        c = self.st["customers"][j["customer_id"]]
        return {**j, "customer_name": c["name"], "suburb": c["suburb"], "zone": c["zone"],
                "end": hm(mins(j["start"]) + j["duration_min"])}

    def _inv_view(self, i):
        return {**i, "outstanding": invoice_outstanding(self.st, i)}


# ---------------- tools ----------------

@tool("Read the office policy handbook. Always follow it.")
def get_policy_handbook(env):
    return {"handbook": POLICY}


@tool("Search customers by name, email, phone, address or suburb (case-insensitive; every word must match). Returns up to 25.",
      query=("string", "search text", True), include_inactive=("boolean", "include deactivated customers", False))
def search_customers(env, query, include_inactive=False):
    q = query.lower().strip()
    toks = re.sub(r"[^a-z0-9@.'-]+", " ", q).split()
    out = []
    for c in env.st["customers"].values():
        if not include_inactive and not c["active"]:
            continue
        hay = " ".join(str(c[k]) for k in ("name", "contact_name", "email", "phone", "address", "suburb")).lower()
        flat = re.sub(r"[^a-z0-9@.'-]+", " ", hay)
        if q in hay or q.replace(" ", "") in hay.replace(" ", "") or (toks and all(t in flat for t in toks)):
            out.append(env._cust_brief(c))
    return {"results": out[:25], "count": len(out)}


@tool("Get one customer's full record, including counts of their jobs, quotes and invoices.",
      customer_id=("string", "customer id e.g. C1042", True))
def get_customer(env, customer_id):
    c = env._get("customers", customer_id, "customer")
    return {**c,
            "job_count": sum(1 for j in env.st["jobs"].values() if j["customer_id"] == customer_id),
            "quote_count": sum(1 for q in env.st["quotes"].values() if q["customer_id"] == customer_id),
            "invoice_count": sum(1 for i in env.st["invoices"].values() if i["customer_id"] == customer_id)}


@tool("Update fields on a customer record. Editable: email, phone, address, notes, active, vip, pensioner.",
      customer_id=("string", "customer id", True),
      fields=("object", "fields to change, e.g. {\"active\": false, \"notes\": \"...\"}", True))
def update_customer(env, customer_id, fields):
    c = env._get("customers", customer_id, "customer")
    allowed = {"email", "phone", "address", "notes", "active", "vip", "pensioner"}
    bad = set(fields) - allowed
    if bad:
        raise ToolError(f"cannot edit {sorted(bad)}")
    c.update(fields)
    return {"ok": True, "customer": env._cust_brief(c)}


@tool("List technicians with licences, zones, max jobs per day, and all recorded leave.")
def list_technicians(env):
    return {"technicians": list(env.st["technicians"].values()),
            "leave": sorted(env.st["leave"].values(), key=lambda l: (l["date_from"], l["tech_id"]))}


@tool("Record a technician absence (sick or annual leave) covering date_from..date_to inclusive.",
      tech_id=("string", "technician id", True), date_from=("string", "YYYY-MM-DD", True),
      date_to=("string", "YYYY-MM-DD", True), leave_type=("string", "sick | annual", True),
      note=("string", "optional note", False))
def record_leave(env, tech_id, date_from, date_to, leave_type, note=""):
    env._get("technicians", tech_id, "technician")
    a, b = _date(date_from, "date_from"), _date(date_to, "date_to")
    if b < a:
        raise ToolError("date_to is before date_from")
    if leave_type not in ("sick", "annual"):
        raise ToolError("leave_type must be sick or annual")
    lid = env.nid("LV")
    env.st["leave"][lid] = {"id": lid, "tech_id": tech_id, "date_from": a, "date_to": b, "type": leave_type,
                            "note": note or ""}
    return {"ok": True, "leave": env.st["leave"][lid]}


@tool("Scheduled (not cancelled/completed) jobs on a date, optionally for one technician, ordered by technician and time.",
      date=("string", "YYYY-MM-DD", True), tech_id=("string", "optional technician id", False))
def get_schedule(env, date, tech_id=None):
    date = _date(date)
    jobs = [env._job_view(j) for j in env.st["jobs"].values()
            if j["date"] == date and j["status"] == "scheduled" and (tech_id is None or j["tech_id"] == tech_id)]
    jobs.sort(key=lambda j: (j["tech_id"], j["start"]))
    off = sorted({l["tech_id"] for l in env.st["leave"].values() if l["date_from"] <= date <= l["date_to"]})
    return {"date": date, "technicians_on_leave": off, "jobs": jobs}


@tool("List jobs with optional filters, newest first, paginated (compact rows; use get_job for detail).",
      customer_id=("string", "filter by customer", False), tech_id=("string", "filter by technician", False),
      status=("string", "scheduled | completed | cancelled", False),
      date_from=("string", "YYYY-MM-DD inclusive", False), date_to=("string", "YYYY-MM-DD inclusive", False),
      limit=("integer", "page size, max 100 (default 50)", False), offset=("integer", "rows to skip", False))
def list_jobs(env, customer_id=None, tech_id=None, status=None, date_from=None, date_to=None, limit=50, offset=0):
    out = []
    df = _date(date_from, "date_from") if date_from else None
    dt_ = _date(date_to, "date_to") if date_to else None
    for j in env.st["jobs"].values():
        if customer_id and j["customer_id"] != customer_id:
            continue
        if tech_id and j["tech_id"] != tech_id:
            continue
        if status and j["status"] != status:
            continue
        if df and j["date"] < df:
            continue
        if dt_ and j["date"] > dt_:
            continue
        out.append(j)
    out.sort(key=lambda j: (j["date"], j["start"]), reverse=True)
    limit = max(1, min(int(limit or 50), 100)); offset = max(0, int(offset or 0))
    rows = []
    for j in out[offset:offset + limit]:
        c = env.st["customers"][j["customer_id"]]
        rows.append({"id": j["id"], "date": j["date"], "start": j["start"], "end": hm(mins(j["start"]) + j["duration_min"]),
                     "status": j["status"], "service_code": j["service_code"], "tech_id": j["tech_id"],
                     "customer_id": j["customer_id"], "customer_name": c["name"], "suburb": c["suburb"],
                     "zone": c["zone"], "price": j["price"]})
    return {"jobs": rows, "total_matching": len(out), "offset": offset, "returned": len(rows)}


@tool("Get one job.", job_id=("string", "job id", True))
def get_job(env, job_id):
    return env._job_view(env._get("jobs", job_id, "job"))


@tool("Book a new job. Price defaults to the price-book price. Duration comes from the price book.",
      customer_id=("string", "customer id", True), service_code=("string", "price-book code", True),
      tech_id=("string", "technician id", True), date=("string", "YYYY-MM-DD", True),
      start_time=("string", "HH:MM", True), price=("number", "override price", False),
      notes=("string", "notes", False), callback_of=("string", "original job id for a CALLBACK", False),
      quote_id=("string", "quote this job comes from", False))
def create_job(env, customer_id, service_code, tech_id, date, start_time, price=None, notes="", callback_of=None,
               quote_id=None):
    env._get("customers", customer_id, "customer")
    svc = env._get("services", service_code, "service")
    env._get("technicians", tech_id, "technician")
    if callback_of:
        env._get("jobs", callback_of, "job")
    if quote_id:
        env._get("quotes", quote_id, "quote")
    jid = env.nid("J")
    j = {"id": jid, "customer_id": customer_id, "service_code": service_code, "tech_id": tech_id,
         "date": _date(date), "start": _time(start_time), "duration_min": svc["duration_min"],
         "price": money(svc["price"] if price is None else price), "status": "scheduled", "notes": notes or "",
         "callback_of": callback_of, "quote_id": quote_id}
    env.st["jobs"][jid] = j
    return {"ok": True, "job": env._job_view(j)}


@tool("Reschedule or reassign a scheduled job, or edit its notes.",
      job_id=("string", "job id", True), tech_id=("string", "new technician", False),
      date=("string", "new date YYYY-MM-DD", False), start_time=("string", "new start HH:MM", False),
      notes=("string", "replace notes", False))
def update_job(env, job_id, tech_id=None, date=None, start_time=None, notes=None):
    j = env._get("jobs", job_id, "job")
    if j["status"] != "scheduled":
        raise ToolError(f"job is {j['status']}, only scheduled jobs can be changed")
    if tech_id:
        env._get("technicians", tech_id, "technician")
        j["tech_id"] = tech_id
    if date:
        j["date"] = _date(date)
    if start_time:
        j["start"] = _time(start_time)
    if notes is not None:
        j["notes"] = notes
    return {"ok": True, "job": env._job_view(j)}


@tool("Cancel a scheduled job.", job_id=("string", "job id", True), reason=("string", "reason", True))
def cancel_job(env, job_id, reason):
    j = env._get("jobs", job_id, "job")
    if j["status"] != "scheduled":
        raise ToolError(f"job is already {j['status']}")
    j["status"] = "cancelled"
    j["notes"] = (j["notes"] + " | " if j["notes"] else "") + f"Cancelled: {reason}"
    return {"ok": True, "job": env._job_view(j)}


@tool("Reassign a job, quote or invoice to a different customer.",
      record_type=("string", "job | quote | invoice", True), record_id=("string", "id", True),
      new_customer_id=("string", "customer id", True))
def reassign_record(env, record_type, record_id, new_customer_id):
    table = {"job": "jobs", "quote": "quotes", "invoice": "invoices"}.get(record_type)
    if not table:
        raise ToolError("record_type must be job, quote or invoice")
    r = env._get(table, record_id, record_type)
    env._get("customers", new_customer_id, "customer")
    r["customer_id"] = new_customer_id
    return {"ok": True}


@tool("The price book: service codes, prices, durations, licence needed and chemicals used per unit.")
def list_services(env):
    return {"services": list(env.st["services"].values())}


@tool("Change a service's price-book price.", service_code=("string", "code", True),
      new_price=("number", "new price in dollars", True))
def update_service_price(env, service_code, new_price):
    s = env._get("services", service_code, "service")
    s["price"] = money(new_price)
    return {"ok": True, "service": s}


@tool("Create a draft quote. Line prices come from the price book; the discount applies to the whole quote.",
      customer_id=("string", "customer id", True),
      lines=("array", "quote lines", True, {"items": {"type": "object", "properties": {
          "service_code": {"type": "string"}, "qty": {"type": "integer", "minimum": 1}},
          "required": ["service_code", "qty"]}}),
      discount_pct=("number", "whole-quote discount percent (0-100)", False),
      notes=("string", "notes", False))
def create_quote(env, customer_id, lines, discount_pct=0, notes=""):
    env._get("customers", customer_id, "customer")
    if not lines:
        raise ToolError("a quote needs at least one line")
    out, sub = [], 0.0
    for l in lines:
        s = env._get("services", l.get("service_code"), "service")
        qty = int(l.get("qty", 1))
        if qty < 1:
            raise ToolError("qty must be >= 1")
        lt = money(s["price"] * qty)
        out.append({"service_code": s["code"], "qty": qty, "unit_price": s["price"], "line_total": lt})
        sub += lt
    disc = float(discount_pct or 0)
    if not 0 <= disc <= 100:
        raise ToolError("discount_pct must be 0-100")
    qid = env.nid("Q")
    q = {"id": qid, "customer_id": customer_id, "lines": out, "subtotal": money(sub), "discount_pct": disc,
         "total": money(sub * (1 - disc / 100)), "status": "draft", "created": env.st["meta"]["today"],
         "notes": notes or ""}
    env.st["quotes"][qid] = q
    return {"ok": True, "quote": q}


@tool("Set a quote's status.", quote_id=("string", "quote id", True),
      status=("string", "sent | pending_approval | accepted | declined | expired", True))
def set_quote_status(env, quote_id, status):
    q = env._get("quotes", quote_id, "quote")
    if status not in ("sent", "pending_approval", "accepted", "declined", "expired"):
        raise ToolError("invalid status")
    q["status"] = status
    return {"ok": True, "quote": q}


@tool("List quotes, optionally by customer or status.", customer_id=("string", "customer id", False),
      status=("string", "status", False))
def list_quotes(env, customer_id=None, status=None):
    out = [q for q in env.st["quotes"].values()
           if (not customer_id or q["customer_id"] == customer_id) and (not status or q["status"] == status)]
    return {"quotes": out}


@tool("Get one quote.", quote_id=("string", "quote id", True))
def get_quote(env, quote_id):
    return env._get("quotes", quote_id, "quote")


@tool("List invoices, oldest issue date first, paginated (compact rows; use get_invoice for lines). "
      "'outstanding' = total - paid - credits.",
      customer_id=("string", "customer id", False), status=("string", "unpaid | partially_paid | paid | void", False),
      due_before=("string", "only invoices due strictly before this date YYYY-MM-DD", False),
      limit=("integer", "page size, max 100 (default 50)", False), offset=("integer", "rows to skip", False))
def list_invoices(env, customer_id=None, status=None, due_before=None, limit=50, offset=0):
    db = _date(due_before, "due_before") if due_before else None
    out = [i for i in env.st["invoices"].values()
           if (not customer_id or i["customer_id"] == customer_id) and (not status or i["status"] == status)
           and (not db or i["due"] < db)]
    out.sort(key=lambda i: (i["issued"], i["id"]))
    limit = max(1, min(int(limit or 50), 100)); offset = max(0, int(offset or 0))
    rows = [{"id": i["id"], "customer_id": i["customer_id"], "customer_name": env.st["customers"][i["customer_id"]]["name"],
             "job_id": i["job_id"], "issued": i["issued"], "due": i["due"], "total": i["total"], "paid": i["paid"],
             "outstanding": invoice_outstanding(env.st, i), "status": i["status"]} for i in out[offset:offset + limit]]
    return {"invoices": rows, "total_matching": len(out), "offset": offset, "returned": len(rows)}


@tool("Get one invoice with its payments and credit notes.", invoice_id=("string", "invoice id", True))
def get_invoice(env, invoice_id):
    i = env._get("invoices", invoice_id, "invoice")
    return {**env._inv_view(i),
            "payments": [p for p in env.st["payments"].values() if p["invoice_id"] == invoice_id],
            "credit_notes": [c for c in env.st["credit_notes"].values() if c["invoice_id"] == invoice_id]}


@tool("Create an invoice. Issue date is today; due date follows the customer's payment terms unless given.",
      customer_id=("string", "customer id", True),
      lines=("array", "invoice lines", True, {"items": {"type": "object", "properties": {
          "description": {"type": "string"}, "amount": {"type": "number"}}, "required": ["description", "amount"]}}),
      job_id=("string", "related job", False), due_date=("string", "YYYY-MM-DD", False))
def create_invoice(env, customer_id, lines, job_id=None, due_date=None):
    c = env._get("customers", customer_id, "customer")
    if job_id:
        env._get("jobs", job_id, "job")
    if not lines:
        raise ToolError("an invoice needs at least one line")
    ls = [{"description": str(l["description"]), "amount": money(l["amount"])} for l in lines]
    today = s2d(env.st["meta"]["today"])
    due = _date(due_date, "due_date") if due_date else (
        today + dt.timedelta(days=30 if c["type"] == "commercial" else 14)).isoformat()
    iid = env.nid("INV")
    inv = {"id": iid, "customer_id": customer_id, "job_id": job_id, "issued": today.isoformat(), "due": due,
           "lines": ls, "total": money(sum(l["amount"] for l in ls)), "paid": 0.0, "status": "unpaid"}
    env.st["invoices"][iid] = inv
    return {"ok": True, "invoice": env._inv_view(inv)}


@tool("Add a line (e.g. a fee) to an unpaid invoice.", invoice_id=("string", "invoice id", True),
      description=("string", "line description", True), amount=("number", "amount", True))
def add_invoice_line(env, invoice_id, description, amount):
    i = env._get("invoices", invoice_id, "invoice")
    if i["status"] in ("paid", "void"):
        raise ToolError(f"invoice is {i['status']}")
    i["lines"].append({"description": description, "amount": money(amount)})
    i["total"] = money(sum(l["amount"] for l in i["lines"]))
    return {"ok": True, "invoice": env._inv_view(i)}


@tool("Record a payment against an invoice (can be partial).", invoice_id=("string", "invoice id", True),
      amount=("number", "amount paid", True), method=("string", "card | bank_transfer | cash", True),
      reference=("string", "bank/payment reference", False))
def record_payment(env, invoice_id, amount, method, reference=""):
    i = env._get("invoices", invoice_id, "invoice")
    if i["status"] in ("paid", "void"):
        raise ToolError(f"invoice is {i['status']}")
    amount = money(amount)
    if amount <= 0:
        raise ToolError("amount must be positive")
    if amount > invoice_outstanding(env.st, i) + 0.001:
        raise ToolError(f"amount exceeds outstanding {invoice_outstanding(env.st, i)}")
    pid = env.nid("PAY")
    env.st["payments"][pid] = {"id": pid, "invoice_id": invoice_id, "amount": amount,
                               "date": env.st["meta"]["today"], "method": method, "reference": reference or ""}
    i["paid"] = money(i["paid"] + amount)
    i["status"] = "paid" if invoice_outstanding(env.st, i) <= 0.001 else "partially_paid"
    return {"ok": True, "invoice": env._inv_view(i)}


@tool("Void an invoice.", invoice_id=("string", "invoice id", True), reason=("string", "reason", True))
def void_invoice(env, invoice_id, reason):
    i = env._get("invoices", invoice_id, "invoice")
    if i["paid"] > 0:
        raise ToolError("cannot void an invoice with payments; use a credit note")
    i["status"] = "void"
    i["void_reason"] = reason
    return {"ok": True}


@tool("Issue a credit note against an invoice.", invoice_id=("string", "invoice id", True),
      amount=("number", "amount", True), reason=("string", "reason", True))
def create_credit_note(env, invoice_id, amount, reason):
    i = env._get("invoices", invoice_id, "invoice")
    cid = env.nid("CN")
    env.st["credit_notes"][cid] = {"id": cid, "invoice_id": invoice_id, "amount": money(amount), "reason": reason,
                                   "date": env.st["meta"]["today"]}
    if invoice_outstanding(env.st, i) <= 0.001:
        i["status"] = "paid"
    return {"ok": True, "credit_note_id": cid}


@tool("Stock levels: on hand, reserved, available, reorder level and reorder quantity.")
def list_inventory(env):
    return {"items": [{**i, "available": i["on_hand"] - i["reserved"]} for i in env.st["inventory"].values()]}


@tool("Reserve stock for a job.", item_id=("string", "inventory item id", True),
      qty=("integer", "quantity", True), job_id=("string", "job id", True))
def reserve_stock(env, item_id, qty, job_id):
    it = env._get("inventory", item_id, "item")
    env._get("jobs", job_id, "job")
    qty = int(qty)
    if qty < 1:
        raise ToolError("qty must be >= 1")
    if it["on_hand"] - it["reserved"] < qty:
        raise ToolError("not enough available stock")
    it["reserved"] += qty
    it.setdefault("reservations", []).append({"job_id": job_id, "qty": qty})
    return {"ok": True, "item": {**it, "available": it["on_hand"] - it["reserved"]}}


@tool("Raise a purchase order with the item's supplier.", item_id=("string", "inventory item id", True),
      qty=("integer", "quantity", True))
def create_purchase_order(env, item_id, qty):
    it = env._get("inventory", item_id, "item")
    pid = env.nid("PO")
    env.st["purchase_orders"][pid] = {"id": pid, "item_id": item_id, "qty": int(qty), "supplier": it["supplier"],
                                      "status": "ordered", "created": env.st["meta"]["today"],
                                      "unit_cost": it.get("unit_cost")}
    return {"ok": True, "purchase_order_id": pid}


@tool("List purchase orders (open ones have status 'ordered').")
def list_purchase_orders(env):
    return {"purchase_orders": sorted(env.st["purchase_orders"].values(), key=lambda p: p["id"])}


@tool("Set an item's on-hand quantity after a physical count (stocktake), keeping an audit record.",
      item_id=("string", "inventory item id", True), counted_on_hand=("integer", "quantity counted", True),
      reason=("string", "reason, e.g. stocktake", True))
def adjust_stock(env, item_id, counted_on_hand, reason):
    it = env._get("inventory", item_id, "item")
    n = int(counted_on_hand)
    if n < 0:
        raise ToolError("counted_on_hand must be >= 0")
    aid = env.nid("ADJ")
    env.st["stock_adjustments"][aid] = {"id": aid, "item_id": item_id, "from": it["on_hand"], "to": n,
                                        "reason": reason, "date": env.st["meta"]["today"]}
    it["on_hand"] = n
    return {"ok": True, "item": {**it, "available": it["on_hand"] - it["reserved"]}}


@tool("List inbox emails (newest first).", unread_only=("boolean", "only unread", False))
def list_emails(env, unread_only=False):
    out = [{k: e[k] for k in ("id", "from", "from_name", "subject", "received", "read")}
           for e in env.st["inbox"].values() if not (unread_only and e["read"])]
    out.sort(key=lambda e: e["received"], reverse=True)
    return {"emails": out}


@tool("Open an email (marks it read).", email_id=("string", "email id", True))
def read_email(env, email_id):
    e = env._get("inbox", email_id, "email")
    e["read"] = True
    return e


@tool("Send an email from the office.", to=("string", "recipient email address", True),
      subject=("string", "subject", True), body=("string", "body", True))
def send_email(env, to, subject, body):
    if "@" not in to:
        raise ToolError("invalid recipient")
    oid = env.nid("OUT")
    env.st["outbox"][oid] = {"id": oid, "to": to.strip().lower(), "subject": subject, "body": body,
                             "sent": NOW.isoformat(timespec="minutes")}
    return {"ok": True, "id": oid}


@tool("Submit the final answer to a question you were asked.", answer=("string", "your answer", True))
def submit_answer(env, answer):
    env.st["answers"].append(str(answer))
    return {"ok": True}


@tool("Call when the task is complete.", summary=("string", "one-line summary of what you did", True))
def finish(env, summary):
    env.done = True
    return {"ok": True}


from . import env_suite  # noqa: E402,F401  (registers the rest of the suite's tools)
from . import env_books  # noqa: E402,F401  (after env_suite: its list_accounts replaces the short one)
