"""Caliper Books: the general ledger behind the Brightside world.

The ledger is derived, the way real accounting software works: invoices, payments, credit notes, approved and paid
supplier bills and coded bank-feed lines post automatically from their own records; everything else is a stored
journal (opening balances, payroll, transfers, depreciation, accruals, corrections). Balances are computed live from
the current state, so any action in any app shows up in the books at once, and a grader can read exact balances at
any date. All arithmetic is in integer cents.

`build_books(st, seed)` writes FY2027 (from 1 July 2026) so it is internally consistent: the operating account's bank
statement agrees with the ledger every month except for genuine deposits in transit, and July to September are
reconciled, adjusted and locked. October is left open with no month-end adjustments: closing it is the job.
"""
from __future__ import annotations

import calendar
import datetime as dt
import random

from .world import TODAY, IdGen, d2s, is_business_day, next_business_day, s2d

FY_START = "2026-07-01"
OPEN_MONTH = "2026-10"          # the month waiting to be closed
BANK = "ACC1"                   # the operating account in bank_accounts

# code, name, type, tax
CHART = [
    ("090", "Business Bank Account (operating)", "bank", "No GST"),
    ("091", "Business Savings Account", "bank", "No GST"),
    ("610", "Accounts receivable", "current_asset", "No GST"),
    ("615", "Provision for doubtful debts", "current_asset", "No GST"),
    ("620", "Prepayments", "current_asset", "No GST"),
    ("720", "Plant and equipment (asset, $1,000 or more)", "fixed_asset", "GST on expenses"),
    ("721", "Accumulated depreciation - plant and equipment", "fixed_asset", "No GST"),
    ("730", "Motor vehicles", "fixed_asset", "GST on expenses"),
    ("731", "Accumulated depreciation - motor vehicles", "fixed_asset", "No GST"),
    ("800", "Accounts payable", "current_liability", "No GST"),
    ("820", "GST", "current_liability", "No GST"),
    ("825", "PAYG withholding payable", "current_liability", "No GST"),
    ("826", "Superannuation payable", "current_liability", "No GST"),
    ("840", "Accrued expenses", "current_liability", "No GST"),
    ("845", "Wages payable", "current_liability", "No GST"),
    ("850", "Suspense", "current_liability", "No GST"),
    ("880", "Owner drawings (personal)", "equity", "No GST"),
    ("960", "Retained earnings", "equity", "No GST"),
    ("970", "Owner funds introduced", "equity", "No GST"),
    ("200", "Sales", "revenue", "GST on income"),
    ("270", "Interest income", "other_income", "Input taxed"),
    ("271", "Gain on disposal of assets", "other_income", "No GST"),
    ("310", "Chemicals and materials", "direct_cost", "GST on expenses"),
    ("400", "Advertising", "expense", "GST on expenses"),
    ("404", "Bank fees", "expense", "GST free"),
    ("405", "Merchant fees", "expense", "GST on expenses"),
    ("416", "Depreciation", "expense", "No GST"),
    ("433", "Insurance", "expense", "GST on expenses"),
    ("447", "Rates and water", "expense", "GST free"),
    ("449", "Motor vehicle - fuel", "expense", "GST on expenses"),
    ("450", "Motor vehicle - repairs and parts", "expense", "GST on expenses"),
    ("453", "Office supplies", "expense", "GST on expenses"),
    ("461", "Tools and small equipment (under $1,000)", "expense", "GST on expenses"),
    ("469", "Rent", "expense", "GST on expenses"),
    ("477", "Wages and salaries", "expense", "No GST"),
    ("478", "Superannuation", "expense", "No GST"),
    ("485", "Subscriptions and software", "expense", "GST on expenses"),
    ("489", "Telephone and internet", "expense", "GST on expenses"),
    ("684", "Bad and doubtful debts", "expense", "No GST"),
    ("688", "Loss on disposal of assets", "expense", "No GST"),
]
GST_CODES = {c for c, _, _, t in CHART if t.startswith("GST on")}
BS_TYPES = ("bank", "current_asset", "fixed_asset", "current_liability", "equity")
PL_TYPES = ("revenue", "other_income", "direct_cost", "expense")
STATEMENT_ONLY = {"deposit", "bill_payment", "payroll", "transfer", "tax", "super", "asset_sale", "bpay"}


# ---------------------------------------------------------------- money and dates
def C(x) -> int:
    """Dollars (float or str) -> integer cents, half away from zero."""
    s = f"{float(x):.6f}"
    neg = s.startswith("-")
    whole, frac = s.lstrip("-").split(".")
    c = int(whole) * 100 + int(frac[:2]) + (1 if int(frac[2]) >= 5 else 0)
    return -c if neg else c


def D(c: int) -> float:
    return round(c / 100, 2)


def div_round(n: int, d: int) -> int:
    """Integer division rounded half away from zero."""
    q, r = divmod(abs(n), d)
    q += 1 if 2 * r >= d else 0
    return q if n >= 0 else -q


def split_gst(total_c: int):
    """GST-inclusive cents -> (exclusive, gst)."""
    ex = div_round(total_c * 10, 11)
    return ex, total_c - ex


def month_end(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{period}-{calendar.monthrange(y, m)[1]:02d}"


def next_month(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{y + (m == 12)}-{(m % 12) + 1:02d}"


def prev_month(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{y - (m == 1)}-{((m - 2) % 12) + 1:02d}"


def months_between(a: str, b: str) -> int:
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (yb - ya) * 12 + mb - ma


def period_name(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{calendar.month_name[m]} {y}"


def account_name(st, code):
    a = st["accounts"].get(code)
    return a["name"] if a else code


# ---------------------------------------------------------------- the ledger
def postings(st):
    """Every ledger posting: (date, code, cents debit-positive, source, ref, narration)."""
    out = []
    add = out.append
    for i in st["invoices"].values():
        if i["status"] == "void" or i["issued"] < FY_START:
            continue
        t = C(i["total"])
        ex, g = split_gst(t)
        nar = f"Invoice {i['id']}"
        add((i["issued"], "610", t, "invoice", i["id"], nar))
        add((i["issued"], "200", -ex, "invoice", i["id"], nar))
        add((i["issued"], "820", -g, "invoice", i["id"], nar))
    for p in st["payments"].values():
        if p["date"] < FY_START:
            continue
        a = C(p["amount"])
        nar = f"Payment {p['id']} on {p['invoice_id']}"
        add((p["date"], "090", a, "payment", p["id"], nar))
        add((p["date"], "610", -a, "payment", p["id"], nar))
    for c in st["credit_notes"].values():
        if c["date"] < FY_START:
            continue
        a = C(c["amount"])
        ex, g = split_gst(a)
        nar = f"Credit note {c['id']} on {c['invoice_id']}"
        add((c["date"], "200", ex, "credit_note", c["id"], nar))
        add((c["date"], "820", g, "credit_note", c["id"], nar))
        add((c["date"], "610", -a, "credit_note", c["id"], nar))
    for b in st["bills"].values():
        if b["status"] not in ("approved", "paid"):
            continue
        if b["date"] >= FY_START:
            nar = f"Bill {b['id']} {b['supplier_name']} {b['supplier_invoice_no']}"
            add((b["date"], b["account_code"], C(b["subtotal"]), "bill", b["id"], nar))
            add((b["date"], "820", C(b["gst"]), "bill", b["id"], nar))
            add((b["date"], "800", -C(b["total"]), "bill", b["id"], nar))
        if b["status"] == "paid" and b.get("paid_date") and b["paid_date"] >= FY_START:
            nar = f"Payment of bill {b['id']} {b['supplier_name']}"
            add((b["paid_date"], "800", C(b["total"]), "bill_payment", b["id"], nar))
            add((b["paid_date"], "090", -C(b["total"]), "bill_payment", b["id"], nar))
    for t in st["bank_transactions"].values():
        if (t.get("account_id", BANK) != BANK or t["type"] in STATEMENT_ONLY or t["date"] < FY_START
                or t["status"] not in ("coded", "reconciled") or not t.get("account_code")):
            continue
        a, code = C(t["amount"]), t["account_code"]
        ex, g = split_gst(abs(a)) if code in GST_CODES else (abs(a), 0)
        nar = f"Bank {t['id']} {t['description']}"
        sign = 1 if a < 0 else -1          # spend debits the account, a receipt credits it
        add((t["date"], code, sign * ex, "bank", t["id"], nar))
        if g:
            add((t["date"], "820", sign * g, "bank", t["id"], nar))
        add((t["date"], "090", a, "bank", t["id"], nar))
    for j in st.get("journals", {}).values():
        for ln in j["lines"]:
            add((j["date"], ln["account_code"], C(ln.get("debit") or 0) - C(ln.get("credit") or 0), "journal",
                 j["id"], j["narration"]))
    return out


def balances_at(st, dates, posts=None):
    """{date: {code: cents}} cumulative balances (all postings dated on or before each date)."""
    posts = postings(st) if posts is None else posts
    dates = sorted(set(dates))
    res = {d: {} for d in dates}
    for d0, code, amt, *_ in posts:
        for d in dates:
            if d0 <= d:
                r = res[d]
                r[code] = r.get(code, 0) + amt
    return res


def balance(st, code, as_at, posts=None):
    return balances_at(st, [as_at], posts)[as_at].get(code, 0)


def activity(st, date_from, date_to, posts=None):
    """{code: cents} net movement between two dates inclusive."""
    posts = postings(st) if posts is None else posts
    out = {}
    for d0, code, amt, *_ in posts:
        if date_from <= d0 <= date_to:
            out[code] = out.get(code, 0) + amt
    return out


def net_profit(st, date_from, date_to, posts=None):
    act = activity(st, date_from, date_to, posts)
    pl = {c for c, a in st["accounts"].items() if a["type"] in PL_TYPES}
    return -sum(v for c, v in act.items() if c in pl)


# ---------------------------------------------------------------- bank statement
def bank_lines(st, acc=BANK):
    return sorted((t for t in st["bank_transactions"].values() if t.get("account_id", BANK) == acc),
                  key=lambda t: (t["date"], t["id"]))


def statement_balance(st, as_at, acc=BANK):
    """Balance per bank at the end of a date: today's balance less every later line."""
    later = sum(C(t["amount"]) for t in bank_lines(st, acc) if t["date"] > as_at)
    return C(st["bank_accounts"][acc]["balance"]) - later


def add_bank_line(st, nid, date, description, amount, type_, status="reconciled", account_code=None, note="",
                  acc=BANK, adjust_balance=True):
    """Add a statement line. adjust_balance keeps every earlier month's statement unchanged (the line is new money)."""
    tid = nid("BT")
    st["bank_transactions"][tid] = {"id": tid, "account_id": acc, "date": date, "description": description,
                                    "amount": round(amount, 2), "type": type_, "status": status,
                                    "account_code": account_code, "note": note}
    if adjust_balance:
        later_or_today = date <= st["meta"]["today"]
        if later_or_today:
            st["bank_accounts"][acc]["balance"] = round(st["bank_accounts"][acc]["balance"] + amount, 2)
    return tid


def deposits_in_transit(st, as_at, acc=BANK):
    """Customer receipts in the ledger on or before as_at whose bank deposit lands after it."""
    late = 0
    for p in st["payments"].values():
        if p["date"] < FY_START or p["date"] > as_at:
            continue
        if settle_date(p["date"]) > as_at:
            late += C(p["amount"])
    return late


def settle_date(d: str) -> str:
    x = s2d(d)
    return d if is_business_day(x) else d2s(next_business_day(x))


# ---------------------------------------------------------------- policy calculations (shared with graders)
def dep_monthly(a) -> int:
    return div_round(C(a["cost"]) - C(a["residual"]), a["life_months"])


def dep_charge(a, period: str) -> int:
    """Straight-line charge for one month (13.5)."""
    start = next_month(a["acquired"][:7])
    if period < start:
        return 0
    if a.get("disposed") and period >= a["disposed"][:7]:
        return 0
    base = C(a["cost"]) - C(a["residual"])
    before = min(dep_monthly(a) * months_between(start, period), base)
    return max(0, min(dep_monthly(a), base - before))


def dep_through(a, period: str) -> int:
    start = next_month(a["acquired"][:7])
    tot, p = 0, start
    while p <= period:
        tot += dep_charge(a, p)
        p = next_month(p)
    return tot


def invoice_outstanding_at(st, inv, as_at) -> int:
    paid = sum(C(p["amount"]) for p in st["payments"].values() if p["invoice_id"] == inv["id"] and p["date"] <= as_at)
    cred = sum(C(c["amount"]) for c in st["credit_notes"].values() if c["invoice_id"] == inv["id"] and c["date"] <= as_at)
    return C(inv["total"]) - paid - cred


def on_payment_plan(st, cid) -> bool:
    return "payment plan" in (st["customers"][cid].get("notes") or "").lower()


def doubtful_target(st, as_at: str):
    """(cents, [invoice ids]) the provision must equal at as_at (13.7)."""
    me = s2d(as_at)
    tot, ids = 0, []
    for i in sorted(st["invoices"].values(), key=lambda x: x["id"]):
        if i["status"] == "void" or i["issued"] > as_at or (me - s2d(i["due"])).days <= 90:
            continue
        if on_payment_plan(st, i["customer_id"]):
            continue
        out = invoice_outstanding_at(st, i, as_at)
        if out > 0:
            tot += split_gst(out)[0]
            ids.append(i["id"])
    return tot, ids


# ---------------------------------------------------------------- world build
OFFICE_PAY = [("EMP2", "Greg Holloway", {"Mon": 50000, "Tue": 50000, "Wed": 50000, "Thu": 50000, "Fri": 50000}),
              ("EMP1", "Dana Kerr", {"Mon": 34615, "Tue": 34615, "Wed": 34615, "Thu": 34615, "Fri": 34616}),
              ("EMP3", "Priya Nair", {"Mon": 24000, "Wed": 24000, "Thu": 24000}),
              ("EMP4", "Jordan Pike", {"Mon": 25000, "Tue": 25000, "Wed": 25000, "Thu": 25000, "Fri": 25000})]
WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def payg(gross_c: int) -> int:
    """Simplified weekly withholding, whole dollars."""
    return max(0, div_round(max(0, gross_c - 35900) * 205, 1000 * 100)) * 100


def _week_pay(st, R, monday: dt.date):
    """{emp_id: {"name", "days": {date: (cents, 'ordinary'|'weekend')}}} for one Monday-Sunday week."""
    rows = {}
    for eid, e in sorted(st["employees"].items()):
        rate = C(e["base_rate"])
        days = {}
        for k in range(7):
            d = monday + dt.timedelta(days=k)
            if k < 5:
                days[d2s(d)] = (div_round(rate * 76, 10), "ordinary")
            elif k == 5 and R.random() < 0.3:
                days[d2s(d)] = (div_round(rate * 4 * 15, 10), "weekend")
        rows[eid] = {"name": e["name"], "days": days}
    for eid, name, plan in OFFICE_PAY:
        days = {}
        for k in range(5):
            d = monday + dt.timedelta(days=k)
            if WD[k] in plan:
                days[d2s(d)] = (plan[WD[k]], "ordinary")
        rows[eid] = {"name": name, "days": days}
    return rows


def _week_totals(rows):
    gross = sup = tax = 0
    for r in rows.values():
        g = sum(c for c, _ in r["days"].values())
        o = sum(c for c, k in r["days"].values() if k == "ordinary")
        gross += g
        sup += div_round(o * 12, 100)
        tax += payg(g)
    return gross, sup, tax


def wages_accrual(week_rows, last_day: str):
    """(gross cents, super cents) earned on or before last_day (13.4)."""
    gross = ordinary = 0
    for r in week_rows.values():
        for d, (c, k) in r["days"].items():
            if d <= last_day:
                gross += c
                ordinary += c if k == "ordinary" else 0
    return gross, div_round(ordinary * 12, 100)


def payroll_doc_body(monday: dt.date, rows):
    days = [monday + dt.timedelta(days=k) for k in range(7)]
    pay = monday + dt.timedelta(days=8)
    head = (f"Payroll summary - week Monday {monday.day} {monday:%b %Y} to Sunday {days[-1].day} {days[-1]:%b %Y} "
            f"(paid Tuesday {pay.day} {pay:%b %Y})\n"
            "Gross pay by day in dollars. Monday-Friday amounts are ordinary time; Saturday and Sunday amounts are "
            "weekend pay (not ordinary time).\n\n")
    cols = ["Employee"] + [f"{WD[k]} {d:%d/%m}" for k, d in enumerate(days)] + ["Week gross"]
    lines = [" | ".join(cols)]
    for eid in sorted(rows):
        r = rows[eid]
        vals = [r["days"].get(d2s(d), (0, ""))[0] for d in days]
        lines.append(" | ".join([f"{r['name']} ({eid})"] + [f"{v / 100:.2f}" for v in vals] + [f"{sum(vals) / 100:.2f}"]))
    return head + "\n".join(lines)


CLASS_ACCOUNTS = {"mv": ("730", "731", "Motor vehicles"), "pe": ("720", "721", "Plant and equipment")}


def _rd(R, a, b):
    return d2s(dt.date.fromisoformat(a) + dt.timedelta(days=R.randint(0, (s2d(b) - s2d(a)).days)))


def make_assets(R):
    """The fixed asset register: same kinds of asset every world, different numbers and dates."""
    f = lambda base, step=10: round(base * R.uniform(0.9, 1.1) / step) * step
    fa5_start = R.choice(["2023-10-05", "2024-02-11", "2025-02-11"])
    return [
        # id, name, class, cost, acquired, life months, residual, disposed
        ("FA1", "Toyota HiAce van (2023) - 482 QXL", "mv", f(52000), _rd(R, "2023-07-03", "2023-09-28"), 60,
         f(12000, 100), None),
        ("FA2", "Toyota HiAce van (2024) - 119 RBT", "mv", f(54500), _rd(R, "2024-02-05", "2024-04-26"), 60,
         f(13000, 100), None),
        ("FA3", "Isuzu D-Max ute (2022) - 807 PLM", "mv", f(48000), _rd(R, "2022-01-10", "2022-03-25"), 60,
         f(10000, 100), _rd(R, "2026-09-03", "2026-09-25")),
        ("FA4", "Ford Transit van (2025) - 233 SKD", "mv", f(58900), _rd(R, "2025-05-05", "2025-06-27"), 60,
         f(14000, 100), None),
        ("FA5", "Thermal imaging camera kit (termite)", "pe", f(7850), fa5_start, 36, 0.0, None),
        ("FA6", "Termite drilling and injection rig", "pe", f(12400), _rd(R, "2020-11-02", "2021-05-28"), 60, 0.0, None),
        ("FA7", "ULV cold fogging machine", "pe", f(3290), _rd(R, "2026-08-03", "2026-08-27"), 48, f(290, 10), None),
        ("FA8", "Office laptop - Dell Latitude", "pe", f(1640), _rd(R, "2026-10-05", "2026-10-28"), 36, 0.0, None),
    ]


def make_prepayments(R):
    f = lambda lo, hi: round(R.uniform(lo, hi) / 10) * 10
    out = [
        # id, description, supplier, expense account, ex-GST amount, service from, service to, paid
        ["PP1", "Business insurance package - QBE policy BPP-448812", "QBE Insurance (Australia)", "433",
         f(8400, 11800), "2026-08", "2027-07", None],
        ["PP2", "RouteMate Pro annual licence (routing and job software)", "RouteMate Software", "485",
         f(3600, 5400), "2026-09", "2027-08", None],
        ["PP3", "Google Ads prepaid campaign - winter termite push", "Google Australia", "400", f(2400, 4800),
         "2026-07", "2026-09", "2026-06-24"],
    ]
    if R.random() < 0.6:
        out.append(["PP4", "AEPMA annual membership and technical updates", "AEPMA", "485", f(1200, 2400),
                    "2026-10", "2027-09", None])
    return out


def prepay_charge(p, period: str) -> int:
    amt, f, t = p[4], p[5], p[6]
    if not (f <= period <= t):
        return 0
    n = months_between(f, t) + 1
    base = div_round(C(amt), n)
    return C(amt) - base * (n - 1) if period == t else base


def build_books(st: dict, seed: int) -> dict:
    from .suite import _bill   # suite imports world; books is imported lazily by world

    R = random.Random(f"books-{seed}")
    nid = IdGen(st)
    today = st["meta"]["today"]
    for k in ("journals", "periods", "reconciliations", "fixed_assets"):
        st.setdefault(k, {})

    # chart of accounts (a superset of the bank-feed chart; existing codes keep their names)
    st["accounts"] = {c: {"code": c, "name": n, "type": t, "tax": x} for c, n, t, x in CHART}

    # suppliers for the prepayments
    base_sup = dict(next(iter(st["suppliers"].values())))
    for sid, name, email, terms, acct in (("SUP9", "QBE Insurance (Australia)", "accounts@qbe.example.com.au", 14, "433"),
                                          ("SUP10", "RouteMate Software", "billing@routemate.example.com", 7, "485"),
                                          ("SUP11", "AEPMA", "membership@aepma.example.com.au", 14, "485")):
        st["suppliers"][sid] = {**base_sup, "id": sid, "name": name, "email": email, "payment_terms_days": terms,
                                "default_account": acct, "kind": "overhead"}

    # service periods on the recurring overhead bills (phone and fuel billed in arrears, rent in advance)
    for b in st["bills"].values():
        y, m = map(int, b["date"][:7].split("-"))
        if b["supplier_id"] in ("SUP4", "SUP5"):
            per = prev_month(b["date"][:7])
        elif b["supplier_id"] == "SUP7":
            per = b["date"][:7]
        else:
            continue
        b["service_period"] = f"1 {period_name(per)} - {month_end(per)[8:]} {period_name(per)}"
        b["service_month"] = per

    # prepayment and asset purchases on account
    assets = make_assets(R)
    pre = make_prepayments(R)
    st["meta"]["prepayments"] = pre
    sups = {"PP1": ("SUP9", "2026-07-24"), "PP2": ("SUP10", "2026-08-28"), "PP4": ("SUP11", "2026-10-07")}
    for p in pre:
        if p[0] not in sups:
            continue
        sid, bd = sups[p[0]]
        what = f"{p[1]}, service 1 {period_name(p[5])} to {month_end(p[6])[8:]} {period_name(p[6])}"
        bid = _bill(st, nid, R, sid, s2d(bd), [(what, 1, p[4])], paid=True)
        st["bills"][bid]["account_code"] = "620"
        p[7] = st["bills"][bid]["paid_date"]
    fa7, fa8 = assets[6], assets[7]
    bf = _bill(st, nid, R, "SUP3", s2d(fa7[4]), [("ULV cold fogging machine (equipment)", 1, fa7[3])], paid=True)
    st["bills"][bf]["account_code"] = "720"
    ex8, g8 = fa8[3], round(fa8[3] * 0.1, 2)
    add_bank_line(st, nid, fa8[4], "DELL AUSTRALIA PTY LTD SYDNEY", -round(ex8 + g8, 2), "card", "coded", "720",
                  adjust_balance=False)

    # monthly Google Ads spend on the card
    for per in ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11"):
        d = d2s(next_business_day(s2d(per + "-02")))
        if d < today:
            add_bank_line(st, nid, d, f"GOOGLE*ADS{R.randint(1000000, 9999999)} SYDNEY", -round(R.uniform(2200, 3100), 2),
                          "card", "coded", "400", adjust_balance=False)

    # fixed asset register
    for aid, name, cls, cost, acq, life, resid, disp in assets:
        ca, aa, cname = CLASS_ACCOUNTS[cls]
        st["fixed_assets"][aid] = {"id": aid, "name": name, "class": cname, "cost_account": ca,
                                   "accumulated_depreciation_account": aa, "cost": cost, "acquired": acq,
                                   "useful_life_months": life, "life_months": life, "residual": resid,
                                   "method": "straight-line, monthly", "status": "disposed" if disp else "active",
                                   "disposed": disp}

    J = st["journals"]

    def journal(date, narration, lines, source="manual", by="Priya Nair", bank_txn=None, reverses=None):
        jid = nid("JNL")
        J[jid] = {"id": jid, "date": date, "narration": narration, "source": source, "created_by": by,
                  "lines": [{"account_code": c, "debit": D(v) if v > 0 else 0.0, "credit": D(-v) if v < 0 else 0.0,
                             "description": ""} for c, v in lines if v],
                  "reverses": reverses, "reversed_by": None, "bank_transaction_id": bank_txn}
        assert sum(v for _, v in lines) == 0, (narration, lines)
        if reverses:
            J[reverses]["reversed_by"] = jid
        return jid

    def accrual(date_end, narration, lines):
        a = journal(date_end, narration, lines)
        nxt = d2s(s2d(date_end) + dt.timedelta(days=1))
        journal(nxt, "Reversal: " + narration, [(c, -v) for c, v in lines], reverses=a)

    # ---- payroll weeks (paid Tuesdays), receipts, super, ATO, asset sale: every statement line except transfers
    weeks = {}
    mon = dt.date(2026, 6, 29)
    while mon + dt.timedelta(days=8) <= TODAY - dt.timedelta(days=6):
        weeks[d2s(mon)] = _week_pay(st, R, mon)
        mon += dt.timedelta(days=7)
    st["meta"]["payroll_weeks"] = sorted(weeks)
    payroll = []
    for wk, rows in sorted(weeks.items()):
        gross, sup, tax = _week_totals(rows)
        pay = d2s(s2d(wk) + dt.timedelta(days=8))
        we = s2d(wk) + dt.timedelta(days=6)
        tid = add_bank_line(st, nid, pay, f"PAYROLL BRIGHTSIDE PEST WE {we:%d/%m/%y}", -D(gross - tax), "payroll",
                            adjust_balance=False)
        payroll.append((pay, gross, sup, tax, tid, wk))

    by_settle = {}
    for p in st["payments"].values():
        if p["date"] >= FY_START:
            s = settle_date(p["date"])
            if s <= today:
                by_settle.setdefault(s, []).append(p)
    for s, ps in sorted(by_settle.items()):
        add_bank_line(st, nid, s, f"DEPOSIT - CUSTOMER RECEIPTS ({len(ps)})", D(sum(C(p["amount"]) for p in ps)),
                      "deposit", note=", ".join(sorted(p["id"] for p in ps)), adjust_balance=False)

    def gst_net(lo, hi):
        tot = 0
        for i in st["invoices"].values():
            if i["status"] != "void" and lo <= i["issued"] <= hi:
                tot += split_gst(C(i["total"]))[1]
        for c in st["credit_notes"].values():
            if lo <= c["date"] <= hi:
                tot -= split_gst(C(c["amount"]))[1]
        for b in st["bills"].values():
            if b["status"] in ("approved", "paid") and lo <= b["date"] <= hi:
                tot -= C(b["gst"])
        return tot

    w13 = payroll[:13]
    open_super = sum(x[2] for x in w13)
    open_payg = sum(x[3] for x in w13)
    open_gst = gst_net("2026-04-01", "2026-06-30")
    t_super_q4 = add_bank_line(st, nid, "2026-07-27", "SUPERCHOICE CLEARING HOUSE Q4", -D(open_super), "super",
                               adjust_balance=False)
    t_ato_q4 = add_bank_line(st, nid, "2026-07-28", "ATO BPAY 551004476 BAS APR-JUN", -D(open_gst + open_payg), "tax",
                             adjust_balance=False)
    q1_super = sum(x[2] for x in payroll if "2026-07-01" <= x[0] <= "2026-09-30")
    t_super_q1 = add_bank_line(st, nid, "2026-10-27", "SUPERCHOICE CLEARING HOUSE Q1", -D(q1_super), "super",
                               adjust_balance=False)
    fa3 = st["fixed_assets"]["FA3"]
    sale_ex = round(R.uniform(18000, 26000) / 100) * 100
    t_sale = add_bank_line(st, nid, fa3["disposed"], "BRISBANE CITY TRUCKS - VEHICLE PURCHASE 807PLM",
                           round(sale_ex * 1.1, 2), "asset_sale", adjust_balance=False)
    t_rates = add_bank_line(st, nid, "2026-08-12", "BPAY BRISBANE CITY COUNCIL RATES Q1", -1172.85, "bpay",
                            adjust_balance=False)

    # ---- transfers: sweep the operating account monthly, landing exactly on today's balance
    others = [t for t in st["bank_transactions"].values() if t.get("account_id", BANK) == BANK and t["date"] > "2026-06-30"]
    target_today = C(st["bank_accounts"][BANK]["balance"])
    s0 = C(R.uniform(38000, 52000))
    sweeps = ["2026-08-03", "2026-09-01", "2026-10-01", "2026-11-02", today]
    for _ in range(40):
        lines = sorted(((t["date"], C(t["amount"])) for t in others), key=lambda x: x[0])
        amounts, bal, i = [], s0, 0
        for k, sd in enumerate(sweeps):
            while i < len(lines) and lines[i][0] < sd:
                bal += lines[i][1]
                i += 1
            if k < len(sweeps) - 1:
                amt = (bal - C(R.uniform(30000, 42000))) // 10000 * 10000
            else:
                amt = s0 + sum(a for _, a in lines) - sum(amounts) - target_today
            amounts.append(amt)
            bal -= amt
        # lowest balance check
        events = sorted(lines + [(sd, -a) for sd, a in zip(sweeps, amounts)], key=lambda x: (x[0], x[1] < 0))
        run, low = s0, s0
        for _, a in events:
            run += a
            low = min(low, run)
        if low >= 200000:
            break
        s0 += 500000
    savings_open = C(R.uniform(60000, 90000))
    st["bank_accounts"]["ACC2"] = {"id": "ACC2", "name": "Brightside Tax Saver", "bsb": "064-118",
                                   "balance": D(savings_open + sum(amounts)), "min_balance_policy": 0.0}
    for sd, a in zip(sweeps, amounts):
        if a >= 0:
            tid = add_bank_line(st, nid, sd, "TRANSFER TO BRIGHTSIDE TAX SAVER", -D(a), "transfer", adjust_balance=False)
            journal(sd, "Transfer to Tax Saver account", [("091", a), ("090", -a)], bank_txn=tid)
        else:
            tid = add_bank_line(st, nid, sd, "TRANSFER FROM BRIGHTSIDE TAX SAVER", D(-a), "transfer", adjust_balance=False)
            journal(sd, "Transfer from Tax Saver account", [("090", -a), ("091", a)], bank_txn=tid)

    # ---- opening balances at 1 July 2026
    def ar_open():
        tot = 0
        for i in st["invoices"].values():
            if i["status"] != "void" and i["issued"] < FY_START:
                tot += max(0, invoice_outstanding_at(st, i, "2026-06-30"))
        return tot

    def ap_open():
        tot = 0
        for b in st["bills"].values():
            if b["status"] in ("approved", "paid") and b["date"] < FY_START:
                if not (b["status"] == "paid" and b.get("paid_date") and b["paid_date"] < FY_START):
                    tot += C(b["total"])
        return tot

    fa_cost = {"720": 0, "730": 0}
    fa_acc = {"721": 0, "731": 0}
    for a in st["fixed_assets"].values():
        if a["acquired"] < FY_START and not (a["disposed"] and a["disposed"] < FY_START):
            fa_cost[a["cost_account"]] += C(a["cost"])
            fa_acc[a["accumulated_depreciation_account"]] -= dep_through(a, "2026-06")
    prov_open, _ = doubtful_target(st, "2026-06-30")
    pp3 = C(pre[2][4])
    lines = [("090", s0), ("091", savings_open), ("610", ar_open()), ("615", -prov_open), ("620", pp3),
             ("720", fa_cost["720"]), ("721", fa_acc["721"]), ("730", fa_cost["730"]), ("731", fa_acc["731"]),
             ("800", -ap_open()), ("820", -open_gst), ("825", -open_payg), ("826", -open_super)]
    lines.append(("960", -sum(v for _, v in lines)))
    journal(FY_START, "Opening balances 1 July 2026 (per FY2026 audited accounts)", lines, source="opening",
            by="Holloway & Co Accountants")

    # ---- payroll, super and tax journals
    for pay, gross, sup, tax, tid, wk in payroll:
        we = s2d(wk) + dt.timedelta(days=6)
        journal(pay, f"Payroll week ending {we:%d %b %Y}", [("477", gross), ("478", sup), ("825", -tax),
                                                            ("826", -sup), ("090", -(gross - tax))],
                source="payroll", by="Payroll system", bank_txn=tid)
    journal("2026-07-27", "Super guarantee Apr-Jun 2026 paid", [("826", open_super), ("090", -open_super)],
            bank_txn=t_super_q4)
    journal("2026-07-28", "BAS Apr-Jun 2026 paid (GST and PAYG withholding)",
            [("820", open_gst), ("825", open_payg), ("090", -(open_gst + open_payg))], bank_txn=t_ato_q4)
    journal("2026-10-27", "Super guarantee Jul-Sep 2026 paid", [("826", q1_super), ("090", -q1_super)],
            bank_txn=t_super_q1)
    journal("2026-08-12", "BCC rates Q1 (Jul-Sep)", [("447", 117285), ("090", -117285)], bank_txn=t_rates)

    # ---- asset sale (FA3, 18 Sep): proceeds incl GST, cost out, depreciation to August
    acc3 = dep_through(fa3, "2026-08")
    gain = C(sale_ex) - (C(fa3["cost"]) - acc3)
    journal(fa3["disposed"], "Sale of Isuzu D-Max ute 807 PLM (FA3)",
            [("090", C(sale_ex) + C(sale_ex * 0.1)), ("820", -C(sale_ex * 0.1)), ("731", acc3), ("730", -C(fa3["cost"])),
             ("271" if gain > 0 else "688", -gain)], bank_txn=t_sale)

    # ---- month-end adjustments for the closed months (the bookkeeper's pattern to learn from)
    for per in ("2026-07", "2026-08", "2026-09"):
        me = month_end(per)
        dep = {"721": 0, "731": 0}
        for a in st["fixed_assets"].values():
            dep[a["accumulated_depreciation_account"]] -= dep_charge(a, per)
        if dep["721"] or dep["731"]:
            journal(me, f"Depreciation {period_name(per)}", [("416", -(dep["721"] + dep["731"])),
                                                              ("721", dep["721"]), ("731", dep["731"])])
        pp = [(p[3], prepay_charge(p, per)) for p in pre]
        pp = [(c, v) for c, v in pp if v]
        if pp:
            journal(me, f"Prepayments expensed {period_name(per)}",
                    pp + [("620", -sum(v for _, v in pp))])
        acc = [(b["account_code"], C(b["subtotal"])) for b in sorted(st["bills"].values(), key=lambda x: x["id"])
               if b.get("service_month") == per and b["date"] > me and b["status"] in ("approved", "paid")]
        if acc:
            accrual(me, f"Accrued expenses {period_name(per)} (bills received after month end)",
                    acc + [("840", -sum(v for _, v in acc))])
        for wk, rows in weeks.items():
            end = d2s(s2d(wk) + dt.timedelta(days=6))
            if wk <= me < end:
                g, s = wages_accrual(rows, me)
                accrual(me, f"Wages accrual {period_name(per)}", [("477", g), ("478", s), ("845", -g), ("826", -s)])
        prev = -balance(st, "615", me)
        tgt, _ = doubtful_target(st, me)
        if tgt != prev:
            journal(me, f"Doubtful debts provision {period_name(per)}", [("684", tgt - prev), ("615", prev - tgt)])

    # ---- documents: payroll summaries for the weeks that span a month end, prepayments register, checklist
    for wk, rows in sorted(weeks.items()):
        end = d2s(s2d(wk) + dt.timedelta(days=6))
        if wk[:7] != end[:7]:
            did = nid("DOC")
            st["documents"][did] = {"id": did, "title": f"Payroll summary - week ending {s2d(end):%d %b %Y}",
                                    "folder": "Payroll", "updated": d2s(s2d(wk) + dt.timedelta(days=8)),
                                    "body": payroll_doc_body(s2d(wk), rows)}
    st["meta"]["week_rows"] = {wk: rows for wk, rows in weeks.items()}
    reg = ["Prepayments register FY2027. Expense each item evenly over the months of its service period "
           "(policy 13.6). Amounts exclude GST.", "",
           "ID | Description | Supplier | Expense account | Amount ex GST | Service period | Paid"]
    for pid, desc, sup, acct, amt, f, t, paid in pre:
        reg.append(f"{pid} | {desc} | {sup} | {acct} {account_name(st, acct)} | ${amt:,.2f} | "
                   f"1 {period_name(f)} to {month_end(t)[8:]} {period_name(t)} | {paid}")
    reg += ["", "Last updated: amortisation posted to the end of September 2026."]
    did = nid("DOC")
    st["documents"][did] = {"id": did, "title": "Prepayments register FY2027", "folder": "Accounts",
                            "updated": "2026-10-09", "body": "\n".join(reg)}
    did = nid("DOC")
    st["documents"][did] = {"id": did, "title": "Month-end close checklist", "folder": "Accounts", "updated": "2026-07-01",
                            "body": CHECKLIST}

    # ---- reconciliations and locks for the closed months
    posts = postings(st)
    for per, locked_on in (("2026-07", "2026-08-11"), ("2026-08", "2026-09-09"), ("2026-09", "2026-10-08")):
        me = month_end(per)
        rid = nid("REC")
        sb = statement_balance(st, me)
        st["reconciliations"][rid] = {"id": rid, "account_id": BANK, "month": per, "statement_balance": D(sb),
                                      "ledger_balance": D(balance(st, "090", me, posts)),
                                      "deposits_in_transit": D(deposits_in_transit(st, me)),
                                      "reconciled_by": "Priya Nair", "date": locked_on}
        st["periods"][per] = {"period": per, "status": "locked", "locked_by": "Priya Nair", "locked_on": locked_on}
    for per in ("2026-10", "2026-11", "2026-12"):
        st["periods"][per] = {"period": per, "status": "open", "locked_by": None, "locked_on": None}
    check_books(st, posts)
    return st


CHECKLIST = """Month-end close checklist (Priya). Follow the handbook, section 13. Close months in order.
1. Bank reconciliation for the operating account (13.2): statement vs ledger, code fees and interest, fix
   differences, leave deposits in transit, record the reconciliation.
2. Accrue bills received after month end for that month's goods or services (13.3). Check service periods.
3. Wages accrual from the payroll summary for the week spanning month end (13.4).
4. Depreciation from the fixed asset register (13.5).
5. Prepayments from the prepayments register (13.6).
6. Doubtful debts provision (13.7).
7. Review suspense and miscodings; fix them (13.8).
8. Lock the month, then report the month's net profit to whoever asked (13.9).
Look at last month's journals if unsure how an entry is laid out."""


def check_books(st, posts=None):
    """Invariants: the ledger balances, and the bank reconciles to deposits in transit at every closed month end."""
    posts = postings(st) if posts is None else posts
    assert sum(p[2] for p in posts) == 0, "trial balance does not balance"
    for per in ("2026-07", "2026-08", "2026-09"):
        me = month_end(per)
        gl = balance(st, "090", me, posts)
        diff = gl - statement_balance(st, me) - deposits_in_transit(st, me)
        assert diff == 0, (per, gl, diff)
