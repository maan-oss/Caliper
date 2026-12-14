"""The rest of Brightside's software suite: staff directory, team chat, calendar, sales CRM (leads + service
contracts + contract documents), accounts payable (suppliers, purchase orders, supplier bills, bank account),
payroll (employees, timesheets) and the document drive.

Generated with its own random stream (seeded from the world seed), so the core world and every task built on it
are unchanged by this module.
"""
from __future__ import annotations

import datetime as dt
import random

from .world import (CLOSURE_DAYS, MANAGER_EMAIL, NOW, OFFICE_EMAIL, TODAY, ZONES, IdGen, d2s, hm,
                    is_business_day, next_business_day, s2d)

OWNER_EMAIL = "greg.holloway@brightsidepest.com.au"
BOOKKEEPER_EMAIL = "priya.nair@brightsidepest.com.au"
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

STAFF = [
    # id, name, role, email, chat handle, work days
    ("EMP1", "Dana Kerr", "Office Manager", MANAGER_EMAIL, "dana", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("EMP2", "Greg Holloway", "Owner and Director", OWNER_EMAIL, "greg", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("EMP3", "Priya Nair", "Bookkeeper (part-time)", BOOKKEEPER_EMAIL, "priya", ["Mon", "Wed", "Thu"]),
    ("EMP4", "Office Coordinator (you)", "Office Coordinator", OFFICE_EMAIL, "office",
     ["Mon", "Tue", "Wed", "Thu", "Fri"]),
]

# chart of accounts used for supplier bills and bank-feed coding
ACCOUNTS = {
    "200": "Sales",
    "310": "Chemicals and materials",
    "449": "Motor vehicle - fuel",
    "450": "Motor vehicle - repairs and parts",
    "453": "Office supplies",
    "461": "Tools and small equipment (under $1,000)",
    "469": "Rent",
    "489": "Telephone and internet",
    "720": "Plant and equipment (asset, $1,000 or more)",
    "880": "Owner drawings (personal)",
}

SUPPLIERS = [
    # id, name, email, payment terms (days), category account, kind
    ("SUP1", "Garrards Brisbane", "accounts@garrards.com.au", 30, "310", "stock"),
    ("SUP2", "Sentricon Supply AU", "accounts@sentriconsupply.com.au", 30, "310", "stock"),
    ("SUP3", "Pest Supply Co", "billing@pestsupplyco.com.au", 14, "310", "stock"),
    ("SUP4", "Telstra Business", "business.billing@telstra.com.au", 14, "489", "overhead"),
    ("SUP5", "Ampol Fuel Card", "fuelcards@ampol.com.au", 14, "449", "overhead"),
    ("SUP6", "Northside Fleet Workshop", "service@northsidefleet.com.au", 14, "450", "overhead"),
    ("SUP7", "Kedron Commercial Property", "accounts@kedroncp.com.au", 7, "469", "overhead"),
    ("SUP8", "Officeworks", "invoices@officeworks.com.au", 14, "453", "overhead"),
]
STOCK_SUPPLIER = {"Garrards Brisbane": "SUP1", "Sentricon Supply AU": "SUP2", "Pest Supply Co": "SUP3"}
UNIT_COST = {"CH-BIF": 38.50, "CH-FIP": 96.00, "BT-STN": 27.40, "RB-BLK": 54.00}  # ex GST

# bank-feed coding rules (merchant keyword -> account); amounts matter for Bunnings (asset threshold)
MERCHANTS = {
    "fuel": ["AMPOL WYNNUM", "BP CHERMSIDE", "SHELL COLES EXPRESS KENMORE", "7-ELEVEN FUEL ASPLEY"],
    "repairs": ["REPCO NUNDAH", "BOB JANE T-MARTS WINDSOR", "SUPERCHEAP AUTO CARINDALE"],
    "office": ["OFFICEWORKS FORTITUDE VALLEY", "AUSTRALIA POST BRISBANE"],
    "tools": ["BUNNINGS 4321 CANNON HILL", "BUNNINGS 7781 KEDRON", "TOTAL TOOLS ROCKLEA"],
    "phone": ["TELSTRA PREPAID RECHARGE", "AUSSIE BROADBAND"],
    "personal": ["DAN MURPHYS NEW FARM", "NETFLIX.COM", "WOOLWORTHS 2241 TOOWONG", "JB HI-FI CHERMSIDE", "UBER EATS"],
}
MERCHANT_ACCOUNT = {"fuel": "449", "repairs": "450", "office": "453", "phone": "489", "personal": "880"}

DOC_SOPS = [
    ("Van pre-start checklist", "SOPs",
     "Before leaving the depot each morning: check tyres, lights, spill kit, PPE, chemical log book and fire "
     "extinguisher. Report any fault in #techs and to the office before driving."),
    ("Chemical spill procedure", "SOPs",
     "Stop the source, contain with the spill kit, keep people and pets away, ventilate, bag waste, record the "
     "incident in the chemical log and tell the office manager the same day."),
    ("Working at heights", "SOPs",
     "Roof voids and ladders over 2 m need a second person on site. Never enter a roof void in a storm."),
]


def _money(x):
    return round(float(x) + 1e-9, 2)


def extend_world(st: dict, seed: int) -> dict:
    R = random.Random(f"suite-{seed}")
    nid = IdGen(st)
    for t in ("staff", "employees", "chat_channels", "chat", "calendar", "leads", "contracts", "documents",
              "suppliers", "bills", "bank_accounts", "bank_transactions", "timesheets", "pay_records", "bas",
              "accounts"):
        st.setdefault(t, {})
    st.setdefault("triggers", [])
    techs = st["technicians"]

    # ---------------- staff + employees ----------------
    for sid, name, role, email, handle, days in STAFF:
        st["staff"][sid] = {"id": sid, "name": name, "role": role, "email": email, "chat_handle": handle,
                            "work_days": days}
    for tid, t in techs.items():
        st["staff"][tid] = {"id": tid, "name": t["name"], "role": "Technician", "email": t["email"],
                            "chat_handle": t["name"].split()[0].lower(), "work_days": WEEKDAYS[:5]}
        st["employees"][tid] = {"id": tid, "name": t["name"], "employment": "full-time",
                                "base_rate": _money(R.choice([33.20, 34.75, 36.10, 37.40, 38.90, 41.25])),
                                "super_rate": 0.12}
    for code, name in ACCOUNTS.items():
        st["accounts"][code] = {"code": code, "name": name}

    # ---------------- chat ----------------
    st["chat_channels"] = {
        "#office": {"id": "#office", "purpose": "Office staff: manager, owner, bookkeeper and the office coordinator",
                    "members": ["EMP1", "EMP2", "EMP3", "EMP4"]},
        "#techs": {"id": "#techs", "purpose": "Technicians and the office",
                   "members": ["EMP1", "EMP4"] + sorted(techs)},
        "#general": {"id": "#general", "purpose": "Everyone at Brightside",
                     "members": ["EMP1", "EMP2", "EMP3", "EMP4"] + sorted(techs)},
    }
    tn = [techs[t]["name"] for t in sorted(techs)]
    noise = [
        ("#general", "EMP2", 4, "16:40", "Great work last week everyone, our busiest week since March."),
        ("#office", "EMP3", 3, "09:05", "Reminder: I'm in Mondays, Wednesdays and Thursdays this month."),
        ("#techs", "T11", 3, "12:20", "Van 2 tyre pressure light is on again, will check at lunch."),
        ("#office", "EMP1", 3, "14:10", "Insurance renewal paperwork is with Greg if anyone needs it."),
        ("#techs", "T14", 3, "15:45", "Spill kit in van 4 is used, can someone order a refill?"),
        ("#general", "EMP1", 3, "16:30", "Christmas closure: last working day is Wed 23 Dec, back Mon 4 Jan."),
        ("#techs", "EMP1", 3, "16:55", "Toolbox meeting Monday 6:30 as usual, coffee is on me."),
    ]
    for ch, author, days_ago, at, text in noise:
        when = dt.datetime.combine(TODAY - dt.timedelta(days=days_ago), dt.time(*map(int, at.split(":"))))
        _chat(st, nid, ch, author, text, when)

    # ---------------- calendar ----------------
    def add_event(title, date, start, end, attendees, location="Office", organiser="EMP1"):
        eid = nid("EV")
        st["calendar"][eid] = {"id": eid, "title": title, "date": d2s(date), "start": start, "end": end,
                               "attendees": sorted(attendees), "location": location, "organiser": organiser,
                               "status": "confirmed", "notes": ""}
        return eid

    d = TODAY
    for _ in range(25):
        if d.weekday() == 0:
            add_event("Toolbox meeting", d, "06:30", "07:00", ["EMP1"] + sorted(techs), "Depot")
        d = next_business_day(d)
    pool_dana = ["Supplier rep: Garrards", "Insurance review", "Call with accountant", "Interview: office trainee",
                 "Fleet lease review", "Council compliance call", "Customer site meeting"]
    pool_greg = ["Bank meeting", "Site visit: commercial quote", "Industry association lunch", "Offsite: planning",
                 "Meeting with landlord", "Strata manager meeting", "Dentist"]
    pool_priya = ["Month-end close", "Payroll review", "Xero clean-up"]
    horizon = []
    d = TODAY
    for _ in range(20):
        horizon.append(d)
        d = next_business_day(d)
    for who, pool, n in (("EMP1", pool_dana, 12), ("EMP2", pool_greg, 12), ("EMP3", pool_priya, 6)):
        for _ in range(n):
            for _try in range(20):
                day = R.choice(horizon)
                if WEEKDAYS[day.weekday()] not in st["staff"][who]["work_days"]:
                    continue
                s = R.choice(range(7 * 60, 16 * 60, 30))
                e = s + R.choice([30, 60, 60, 90, 120])
                if e > 17 * 60:
                    continue
                busy = [ev for ev in st["calendar"].values() if who in ev["attendees"] and ev["date"] == d2s(day)
                        and not (_m(ev["end"]) <= s or _m(ev["start"]) >= e)]
                if busy:
                    continue
                others = []
                if who != "EMP3" and R.random() < 0.3:
                    others = [R.choice([x for x in ("EMP1", "EMP2") if x != who])]
                    if any(ev for ev in st["calendar"].values() if others[0] in ev["attendees"] and
                           ev["date"] == d2s(day) and not (_m(ev["end"]) <= s or _m(ev["start"]) >= e)):
                        others = []
                add_event(R.choice(pool), day, hm(s), hm(e), [who] + others, R.choice(["Office", "Online", "On site"]),
                          who)
                break

    # ---------------- suppliers, POs, bills, bank ----------------
    for sid, name, email, terms, acct, kind in SUPPLIERS:
        st["suppliers"][sid] = {"id": sid, "name": name, "email": email, "payment_terms_days": terms,
                                "default_account": acct, "kind": kind}
    for iid, it in st["inventory"].items():
        it["unit_cost"] = UNIT_COST[iid]
    st["bank_accounts"]["ACC1"] = {"id": "ACC1", "name": "Brightside Operating", "bsb": "064-118",
                                   "balance": _money(R.randint(21000, 29000) + R.choice([0.0, 0.35, 0.8])),
                                   "min_balance_policy": 5000.00}
    # six months of history: received stock POs with paid bills; monthly overhead bills, paid
    month0 = dt.date(2026, 5, 1)
    m = month0
    while m <= dt.date(2026, 11, 1):
        nxt = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        for iid, it in st["inventory"].items():
            if R.random() < 0.55:
                sup = STOCK_SUPPLIER[it["supplier"]]
                od = m + dt.timedelta(days=R.randint(1, 18))
                if od >= TODAY - dt.timedelta(days=5):
                    continue
                qty = it["reorder_qty"]
                pid = nid("PO")
                rd = od + dt.timedelta(days=R.randint(2, 5))
                st["purchase_orders"][pid] = {"id": pid, "item_id": iid, "qty": qty, "supplier": it["supplier"],
                                              "status": "received", "created": d2s(od), "received": d2s(rd),
                                              "unit_cost": UNIT_COST[iid]}
                _bill(st, nid, R, sup, rd, [(it["name"], qty, UNIT_COST[iid])], po=pid,
                      paid=rd + dt.timedelta(days=st["suppliers"][sup]["payment_terms_days"]) < TODAY)
        for sup, lo, hi, day in (("SUP4", 165, 215, 3), ("SUP5", 1650, 2400, 2), ("SUP7", 4200, 4200, 1)):
            bd = m + dt.timedelta(days=day - 1)
            if bd >= TODAY - dt.timedelta(days=3):
                continue
            amt = _money(R.uniform(lo, hi)) if lo != hi else lo
            desc = {"SUP4": "Business mobile and internet plan", "SUP5": "Monthly fuel card statement",
                    "SUP7": "Rent - 14 Kedron Park Rd"}[sup]
            _bill(st, nid, R, sup, bd, [(desc, 1, amt)],
                  paid=bd + dt.timedelta(days=st["suppliers"][sup]["payment_terms_days"]) < TODAY)
        if R.random() < 0.5:
            bd = m + dt.timedelta(days=R.randint(5, 25))
            if bd < TODAY - dt.timedelta(days=3):
                _bill(st, nid, R, "SUP6", bd, [("Van service and parts", 1, _money(R.uniform(380, 1250)))],
                      paid=bd + dt.timedelta(days=14) < TODAY)
        m = nxt
    # coded card spend history (reconciled)
    d = TODAY - dt.timedelta(days=120)
    while d < TODAY - dt.timedelta(days=2):
        if R.random() < 0.35:
            kind = R.choice(["fuel", "fuel", "repairs", "office", "tools", "phone"])
            amt = _money(R.uniform(25, 260)) if kind != "tools" else _money(R.uniform(40, 640))
            acct = MERCHANT_ACCOUNT.get(kind, "461")
            tid = nid("BT")
            st["bank_transactions"][tid] = {"id": tid, "account_id": "ACC1", "date": d2s(d),
                                            "description": R.choice(MERCHANTS[kind]), "amount": -amt,
                                            "type": "card", "status": "coded", "account_code": acct, "note": ""}
        d += dt.timedelta(days=1)

    # ---------------- payroll: last week's timesheets (Mon 9 - Sun 15 Nov) ----------------
    wk = TODAY - dt.timedelta(days=7)
    sick = R.choice(sorted(techs))
    sick_day = wk + dt.timedelta(days=R.randint(0, 4))
    lid = nid("LV")
    st["leave"][lid] = {"id": lid, "tech_id": sick, "date_from": d2s(sick_day), "date_to": d2s(sick_day),
                        "type": "sick", "note": "Sick (medical certificate provided)"}
    for tid in sorted(techs):
        entries = []
        for k in range(7):
            day = wk + dt.timedelta(days=k)
            if k < 5:
                h = 0.0 if (tid == sick and day == sick_day) else R.choice([7.6, 7.6, 8.0, 8.5, 9.0, 9.5, 10.0])
            elif k == 5:
                h = R.choice([0.0, 0.0, 0.0, 4.0, 5.0])
            else:
                h = 0.0
            entries.append({"date": d2s(day), "day": WEEKDAYS[k], "hours": h})
        tsid = nid("TS")
        st["timesheets"][tsid] = {"id": tsid, "employee_id": tid, "week_start": d2s(wk), "entries": entries,
                                  "status": "submitted", "note": ""}

    # ---------------- CRM: leads ----------------
    custs = sorted(st["customers"].values(), key=lambda c: c["id"])
    interests = ["Termite inspection", "General pest spray", "Rats in the roof", "Possum in the roof",
                 "Pre-purchase termite inspection", "Cockroaches in the kitchen", "Wasp nest"]
    for _ in range(22):
        created = TODAY - dt.timedelta(days=R.randint(3, 75))
        if R.random() < 0.5:
            c = R.choice(custs)
            nm, email, phone, addr, sub, cid = (c["contact_name"], c["email"], c["phone"], c["address"],
                                                c["suburb"], c["id"])
            status = R.choice(["booked", "quoted", "won"])
        else:
            nm = f"{R.choice(['Ivy', 'Rory', 'Nadia', 'Felix', 'Tessa', 'Jai', 'Elena', 'Hugo', 'Maya'])} " \
                 f"{R.choice(['Barnes', 'Doyle', 'Kemp', 'Lowe', 'Nash', 'Quinn', 'Sato', 'Vance', 'Yates'])}"
            email = nm.lower().replace(" ", ".") + "@" + R.choice(["gmail.com", "outlook.com"])
            phone = f"04{R.randint(10, 99)} {R.randint(100, 999)} {R.randint(100, 999)}"
            sub = R.choice([s for z in ZONES.values() for s in z])
            addr, cid = f"{R.randint(1, 200)} {R.choice(['Banksia St', 'Hill Rd', 'Creek Rd', 'Elm Ave'])}", None
            status = R.choice(["lost", "lost", "contacted", "stale"])
        lid = nid("LD")
        st["leads"][lid] = {"id": lid, "created": d2s(created), "source": R.choice(["web_form", "phone", "referral"]),
                            "name": nm, "email": email, "phone": phone, "address": addr, "suburb": sub,
                            "message": R.choice(interests), "status": status, "customer_id": cid, "job_id": None,
                            "last_contact": d2s(created + dt.timedelta(days=R.randint(0, 3))), "notes": ""}

    # ---------------- contracts + contract documents ----------------
    com = [c for c in custs if c["type"] == "commercial" and c["active"]]
    for c in R.sample(com, min(14, len(com))):
        end = TODAY + dt.timedelta(days=R.randint(40, 330))
        start = end.replace(year=end.year - 1) + dt.timedelta(days=1)
        svc = R.choice(["GP-COM", "GP-COM", "ROD-BAIT"])
        _contract(st, nid, R, c, svc, start, end)
    add_docs(st)
    return st


def _m(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def _chat(st, nid, channel, author, text, when, reply_to=None):
    mid = nid("MSG")
    who = st["staff"][author]
    st["chat"][mid] = {"id": mid, "channel": channel, "author_id": author, "author": who["name"],
                       "text": text, "ts": when.isoformat(timespec="minutes"), "reply_to": reply_to}
    return mid


def _bill(st, nid, R, sup, date, lines, po=None, paid=False, status=None, inv_no=None):
    s = st["suppliers"][sup]
    ex = _money(sum(q * p for _, q, p in lines))
    gst = _money(ex * 0.10)
    bid = nid("BILL")
    no = inv_no or f"{s['name'][:3].upper()}-{R.randint(10000, 99999)}"
    st["bills"][bid] = {
        "id": bid, "supplier_id": sup, "supplier_name": s["name"], "supplier_invoice_no": no, "date": d2s(date),
        "due": d2s(date + dt.timedelta(days=s["payment_terms_days"])), "po_id": po,
        "lines": [{"description": dsc, "qty": q, "unit_price": _money(p), "amount": _money(q * p)} for dsc, q, p in lines],
        "subtotal": ex, "gst": gst, "total": _money(ex + gst),
        "status": status or ("paid" if paid else "approved"), "account_code": s["default_account"],
        "owner_approved": False, "paid_date": None, "note": ""}
    b = st["bills"][bid]
    if b["status"] == "paid":
        b["paid_date"] = d2s(min(TODAY - dt.timedelta(days=1), s2d(b["due"])))
        tid = nid("BT")
        st["bank_transactions"][tid] = {"id": tid, "account_id": "ACC1", "date": b["paid_date"],
                                        "description": f"BILL PAYMENT {s['name'].upper()} {no}",
                                        "amount": -b["total"], "type": "bill_payment", "status": "reconciled",
                                        "account_code": s["default_account"], "note": bid}
    return bid


CLAUSES = {
    "fixed": "On renewal, the price per visit stays the same for the renewed 12-month term.",
    "pct": "On renewal, the price per visit increases by {p}% for the renewed 12-month term (rounded to the nearest cent).",
    "notice": "Either party may end this agreement by written notice at least 30 days before the end date. Without "
              "notice, it renews for 12 months and the price per visit increases by {p}% (rounded to the nearest cent).",
}


def _contract(st, nid, R, c, svc, start, end, kind=None, pct=None, price=None, visits=None):
    kind = kind or R.choice(["fixed", "pct", "pct", "notice"])
    pct = pct if pct is not None else R.choice([3, 3.5, 4, 5])
    visits = visits or (R.choice([4, 6, 12]) if svc == "GP-COM" else R.choice([6, 12]))
    base = st["services"][svc]["price"]
    price = price or _money(base * R.choice([0.88, 0.9, 0.95, 1.0]))
    ctid = nid("CT")
    docid = nid("DOC")
    clause = CLAUSES[kind].format(p=pct)
    body = (f"SERVICE AGREEMENT {ctid}\n\nBetween Brightside Pest & Property Services and {c['name']} "
            f"({c['address']}, {c['suburb']}).\n\n1. Services: {st['services'][svc]['name']}, {visits} visits per year.\n"
            f"2. Price: ${price:,.2f} per visit (GST inclusive), invoiced after each visit, 30-day terms.\n"
            f"3. Term: {start.strftime('%-d %B %Y')} to {end.strftime('%-d %B %Y')}.\n"
            f"4. Access: the client will provide access to all areas, including roof voids and storerooms.\n"
            f"5. Renewal: {clause}\n"
            f"6. Warranty: re-treatment between scheduled visits is free if pest activity returns within 30 days.\n")
    st["documents"][docid] = {"id": docid, "title": f"Service agreement {ctid} - {c['name']}", "folder": "Contracts",
                              "updated": d2s(start), "body": body}
    st["contracts"][ctid] = {"id": ctid, "customer_id": c["id"], "customer_name": c["name"], "service_code": svc,
                             "visits_per_year": visits, "price_per_visit": price, "start": d2s(start), "end": d2s(end),
                             "status": "active", "document_id": docid, "renewal_terms": kind, "notes": ""}
    st["contracts"][ctid]["_pct"] = pct  # hidden from tools (stripped in views); graders use it
    return ctid


def add_docs(st):
    """Static documents (SOPs, supplier price list)."""
    nid = IdGen(st)
    for title, folder, body in DOC_SOPS:
        did = nid("DOC")
        st["documents"][did] = {"id": did, "title": title, "folder": folder, "updated": "2026-02-10", "body": body}
    did = nid("DOC")
    lines = "\n".join(f"- {it['name']} ({iid}): ${UNIT_COST[iid]:.2f} per {it['unit']} ex GST ({it['supplier']})"
                      for iid, it in st["inventory"].items())
    st["documents"][did] = {"id": did, "title": "Agreed supplier prices 2026", "folder": "Suppliers",
                            "updated": "2026-01-15",
                            "body": "Prices agreed for 2026. Purchase orders are raised at these unit costs.\n" + lines}
