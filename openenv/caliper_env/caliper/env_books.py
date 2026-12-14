"""Ledger tools: chart of accounts, reports, journals, fixed assets, bank statement, reconciliations and periods.

Like real accounting software, the ledger enforces bookkeeping mechanics (journals balance; locked months refuse
postings) but not accounting judgement: it will happily accept a wrong account, a wrong amount or a missing accrual.
"""
from __future__ import annotations

import datetime as dt

from . import books as B
from .env import ToolError, _date, tool
from .world import s2d

TYPE_ORDER = {t: k for k, t in enumerate(B.BS_TYPES + B.PL_TYPES)}


def _locked(env, date):
    if date < B.FY_START:
        return True
    p = env.st["periods"].get(date[:7])
    return bool(p and p["status"] == "locked")


def _acct(env, code):
    code = str(code).strip()
    if code not in env.st["accounts"]:
        raise ToolError(f"unknown account code {code}")
    return code


def _rows(env, bal, codes=None):
    out = []
    for c, a in sorted(env.st["accounts"].items(), key=lambda kv: (TYPE_ORDER[kv[1]["type"]], kv[0])):
        v = bal.get(c, 0)
        if codes is not None and c not in codes:
            continue
        if v or codes is not None:
            out.append({"code": c, "name": a["name"], "type": a["type"], "debit": B.D(v) if v > 0 else 0.0,
                        "credit": B.D(-v) if v < 0 else 0.0})
    return out


@tool("Chart of accounts: code, name, type and GST treatment.")
def list_accounts(env):
    return {"accounts": sorted(env.st["accounts"].values(),
                               key=lambda a: (TYPE_ORDER[a["type"]], a["code"]))}


@tool("Trial balance at the end of a date (balance sheet accounts cumulative; income and expense accounts for the "
      "financial year to date, which starts 1 July).", as_at=("string", "YYYY-MM-DD (default today)", False))
def get_trial_balance(env, as_at=None):
    d = _date(as_at, "as_at") if as_at else env.st["meta"]["today"]
    bal = B.balances_at(env.st, [d])[d]
    rows = _rows(env, bal)
    return {"as_at": d, "accounts": rows, "total_debit": round(sum(r["debit"] for r in rows), 2),
            "total_credit": round(sum(r["credit"] for r in rows), 2)}


@tool("Profit and loss between two dates (inclusive): income, cost of sales and expenses by account, and net profit.",
      date_from=("string", "YYYY-MM-DD", True), date_to=("string", "YYYY-MM-DD", True))
def get_profit_and_loss(env, date_from, date_to):
    a, b = _date(date_from, "date_from"), _date(date_to, "date_to")
    act = B.activity(env.st, a, b)
    sec = {}
    for c, acc in env.st["accounts"].items():
        if acc["type"] in B.PL_TYPES and act.get(c):
            sec.setdefault(acc["type"], []).append({"code": c, "name": acc["name"], "amount": B.D(
                -act[c] if acc["type"] in ("revenue", "other_income") else act[c])})
    for v in sec.values():
        v.sort(key=lambda r: r["code"])
    tot = {k: round(sum(r["amount"] for r in v), 2) for k, v in sec.items()}
    profit = B.D(B.net_profit(env.st, a, b))
    return {"date_from": a, "date_to": b, "income": sec.get("revenue", []), "other_income": sec.get("other_income", []),
            "cost_of_sales": sec.get("direct_cost", []), "expenses": sec.get("expense", []), "totals": tot,
            "net_profit": profit}


@tool("Balance sheet at the end of a date. Current-year earnings are shown as one line in equity.",
      as_at=("string", "YYYY-MM-DD (default today)", False))
def get_balance_sheet(env, as_at=None):
    d = _date(as_at, "as_at") if as_at else env.st["meta"]["today"]
    posts = B.postings(env.st)
    bal = B.balances_at(env.st, [d], posts)[d]
    out = {"assets": [], "liabilities": [], "equity": []}
    for c, a in sorted(env.st["accounts"].items()):
        v = bal.get(c, 0)
        if not v or a["type"] in B.PL_TYPES:
            continue
        if a["type"] in ("bank", "current_asset", "fixed_asset"):
            out["assets"].append({"code": c, "name": a["name"], "amount": B.D(v)})
        elif a["type"] == "current_liability":
            out["liabilities"].append({"code": c, "name": a["name"], "amount": B.D(-v)})
        else:
            out["equity"].append({"code": c, "name": a["name"], "amount": B.D(-v)})
    cye = B.net_profit(env.st, B.FY_START, d, posts)
    out["equity"].append({"code": None, "name": "Current year earnings", "amount": B.D(cye)})
    ta = round(sum(r["amount"] for r in out["assets"]), 2)
    tl = round(sum(r["amount"] for r in out["liabilities"]), 2)
    te = round(sum(r["amount"] for r in out["equity"]), 2)
    return {"as_at": d, **out, "total_assets": ta, "total_liabilities": tl, "net_assets": round(ta - tl, 2),
            "total_equity": te}


@tool("Every posting to one account between two dates with the opening and closing balance (debits positive) and "
      "where each posting came from (invoice, payment, credit_note, bill, bill_payment, bank, journal). "
      "group_receipts=true shows each day's customer receipts as one line.",
      account_code=("string", "account code", True), date_from=("string", "YYYY-MM-DD", True),
      date_to=("string", "YYYY-MM-DD", True), group_receipts=("boolean", "one line per day for customer receipts", False),
      offset=("integer", "rows to skip (default 0)", False), limit=("integer", "max rows (default 100, max 120)", False))
def get_account_transactions(env, account_code, date_from, date_to, group_receipts=False, offset=0, limit=100):
    code = _acct(env, account_code)
    a, b = _date(date_from, "date_from"), _date(date_to, "date_to")
    posts = B.postings(env.st)
    opening = sum(p[2] for p in posts if p[1] == code and p[0] < a)
    rows = sorted((p for p in posts if p[1] == code and a <= p[0] <= b), key=lambda p: (p[0], p[3], p[4]))
    if group_receipts:
        grouped, day = [], {}
        for p in rows:
            if p[3] == "payment":
                g = day.get(p[0])
                if g is None:
                    g = day[p[0]] = [p[0], code, 0, "payment", [], ""]
                    grouped.append(g)
                g[2] += p[2]
                g[4].append(p[4])
            else:
                grouped.append(list(p))
        for g in grouped:
            if isinstance(g[4], list):
                n = len(g[4])
                g[4], g[5] = f"{n} receipts", f"Customer receipts ({n}): {g[4][0]}" + (f" ... {g[4][-1]}" if n > 1 else "")
        rows = [tuple(g) for g in grouped]
    run, out = opening, []
    for d, _, amt, src, ref, nar in rows:
        run += amt
        out.append({"date": d, "source": src, "ref": ref, "narration": nar, "debit": B.D(amt) if amt > 0 else 0.0,
                    "credit": B.D(-amt) if amt < 0 else 0.0, "balance": B.D(run)})
    off, lim = max(0, int(offset or 0)), max(1, min(120, int(limit or 100)))
    return {"account": {"code": code, "name": env.st["accounts"][code]["name"]}, "opening_balance": B.D(opening),
            "closing_balance": B.D(run), "postings": out[off:off + lim], "count": len(out), "offset": off,
            "returned": len(out[off:off + lim])}


@tool("List manual and system journals (not the automatic postings from invoices, bills and the bank feed), newest "
      "first.", date_from=("string", "YYYY-MM-DD", False), date_to=("string", "YYYY-MM-DD", False),
      source=("string", "manual | payroll | opening", False),
      account_code=("string", "only journals with a line on this account", False))
def list_journals(env, date_from=None, date_to=None, source=None, account_code=None):
    a = _date(date_from, "date_from") if date_from else None
    b = _date(date_to, "date_to") if date_to else None
    out = []
    for j in env.st["journals"].values():
        if (a and j["date"] < a) or (b and j["date"] > b) or (source and j["source"] != source):
            continue
        if account_code and not any(ln["account_code"] == str(account_code) for ln in j["lines"]):
            continue
        out.append({"id": j["id"], "date": j["date"], "narration": j["narration"], "source": j["source"],
                    "created_by": j["created_by"], "total": round(sum(ln["debit"] for ln in j["lines"]), 2),
                    "accounts": sorted({ln["account_code"] for ln in j["lines"]}), "reverses": j["reverses"],
                    "reversed_by": j["reversed_by"]})
    out.sort(key=lambda j: (j["date"], j["id"]), reverse=True)
    return {"journals": out, "count": len(out)}


@tool("Get one journal with its lines.", journal_id=("string", "journal id", True))
def get_journal(env, journal_id):
    return env._get("journals", journal_id, "journal")


def _new_journal(env, date, narration, lines, reverses=None):
    jid = env.nid("JNL")
    env.st["journals"][jid] = {"id": jid, "date": date, "narration": narration, "source": "manual",
                               "created_by": "Office Coordinator", "lines": lines, "reverses": reverses,
                               "reversed_by": None, "bank_transaction_id": None}
    if reverses:
        env.st["journals"][reverses]["reversed_by"] = jid
    return jid


@tool("Post a manual journal. Each line has an account_code and either a debit or a credit (positive, 2 decimals); "
      "debits must equal credits. Amounts exclude GST unless you add a line to 820 GST yourself. reverse_on posts the "
      "exact reversal on that date as well (for accruals).",
      date=("string", "journal date YYYY-MM-DD", True), narration=("string", "what the journal is for", True),
      lines=("array", "journal lines", True, {"items": {"type": "object", "properties": {
          "account_code": {"type": "string"}, "debit": {"type": "number"}, "credit": {"type": "number"},
          "description": {"type": "string"}}, "required": ["account_code"]}}),
      reverse_on=("string", "optional reversal date YYYY-MM-DD", False))
def post_journal(env, date, narration, lines, reverse_on=None):
    d = _date(date)
    if _locked(env, d):
        raise ToolError(f"{d[:7]} is locked (or before the financial year); post in an open month")
    if not narration or not str(narration).strip():
        raise ToolError("a narration is required")
    if not isinstance(lines, list) or len(lines) < 2:
        raise ToolError("a journal needs at least two lines")
    clean, dr, cr = [], 0, 0
    for k, ln in enumerate(lines):
        if not isinstance(ln, dict):
            raise ToolError(f"line {k + 1} must be an object")
        code = _acct(env, ln.get("account_code"))
        try:
            de, ce = B.C(ln.get("debit") or 0), B.C(ln.get("credit") or 0)
        except (TypeError, ValueError):
            raise ToolError(f"line {k + 1}: debit and credit must be numbers")
        if de < 0 or ce < 0 or (de > 0) == (ce > 0):
            raise ToolError(f"line {k + 1}: give a positive debit or a positive credit, not both")
        dr, cr = dr + de, cr + ce
        clean.append({"account_code": code, "debit": B.D(de), "credit": B.D(ce),
                      "description": str(ln.get("description") or "")})
    if dr != cr:
        raise ToolError(f"journal does not balance: debits {B.D(dr):.2f}, credits {B.D(cr):.2f}")
    rv = None
    if reverse_on:
        rv = _date(reverse_on, "reverse_on")
        if rv <= d:
            raise ToolError("reverse_on must be after the journal date")
        if _locked(env, rv):
            raise ToolError(f"{rv[:7]} is locked")
    jid = _new_journal(env, d, str(narration).strip(), clean)
    out = {"ok": True, "journal_id": jid}
    if rv:
        flip = [{**ln, "debit": ln["credit"], "credit": ln["debit"]} for ln in clean]
        out["reversal_journal_id"] = _new_journal(env, rv, "Reversal: " + str(narration).strip(), flip, reverses=jid)
    return out


@tool("Reverse a posted journal on a date (posts the opposite entry and links the two).",
      journal_id=("string", "journal id", True), date=("string", "reversal date YYYY-MM-DD", True))
def reverse_journal(env, journal_id, date):
    j = env._get("journals", journal_id, "journal")
    d = _date(date)
    if j["reversed_by"]:
        raise ToolError(f"already reversed by {j['reversed_by']}")
    if j["source"] == "opening":
        raise ToolError("opening balances cannot be reversed")
    if _locked(env, d):
        raise ToolError(f"{d[:7]} is locked")
    flip = [{**ln, "debit": ln["credit"], "credit": ln["debit"]} for ln in j["lines"]]
    return {"ok": True, "journal_id": _new_journal(env, d, "Reversal: " + j["narration"], flip, reverses=journal_id)}


@tool("Fixed asset register: cost, purchase date, useful life, residual value, status and disposal date, with "
      "accumulated depreciation and book value as posted in the ledger to the end of the last locked month.")
def list_fixed_assets(env):
    lock = max((p for p, v in env.st["periods"].items() if v["status"] == "locked"), default="2026-06")
    out = []
    for a in env.st["fixed_assets"].values():
        acc = B.dep_through(a, lock) if not (a["disposed"] and a["disposed"][:7] <= lock) else None
        out.append({k: a[k] for k in ("id", "name", "class", "cost_account", "accumulated_depreciation_account",
                                      "cost", "acquired", "useful_life_months", "residual", "method", "status",
                                      "disposed")}
                   | {"accumulated_depreciation_to": lock,
                      "accumulated_depreciation": B.D(acc) if acc is not None else None,
                      "book_value": B.D(B.C(a["cost"]) - acc) if acc is not None else None})
    return {"assets": out}


@tool("The operating account's bank statement for a month: opening balance, every line with its running balance, "
      "and the closing balance.", month=("string", "YYYY-MM", True))
def get_bank_statement(env, month):
    m = str(month)[:7]
    try:
        s2d(m + "-01")
    except ValueError:
        raise ToolError("month must be YYYY-MM")
    first, last = m + "-01", B.month_end(m)
    prev = (s2d(first) - dt.timedelta(days=1)).isoformat()
    bal = B.statement_balance(env.st, prev)
    opening, rows = bal, []
    for t in B.bank_lines(env.st):
        if first <= t["date"] <= last:
            bal += B.C(t["amount"])
            rows.append({"id": t["id"], "date": t["date"], "description": t["description"], "type": t["type"],
                         "amount": t["amount"],
                         "balance": B.D(bal), "status": t["status"], "account_code": t.get("account_code")})
    return {"account": env.st["bank_accounts"][B.BANK]["name"], "month": m, "opening_balance": B.D(opening),
            "lines": rows, "closing_balance": B.D(bal)}


@tool("Record the month's bank reconciliation for the operating account with the statement's closing balance. "
      "Returns the ledger balance (account 090) at month end and the raw difference.",
      month=("string", "YYYY-MM", True), statement_balance=("number", "statement closing balance", True),
      note=("string", "explanation of any timing differences", False))
def record_bank_reconciliation(env, month, statement_balance, note=""):
    m = str(month)[:7]
    if _locked(env, m + "-01"):
        raise ToolError(f"{m} is locked")
    me = B.month_end(m)
    gl = B.balance(env.st, "090", me)
    rid = env.nid("REC")
    env.st["reconciliations"][rid] = {"id": rid, "account_id": B.BANK, "month": m,
                                      "statement_balance": B.D(B.C(statement_balance)), "ledger_balance": B.D(gl),
                                      "deposits_in_transit": None, "reconciled_by": "Office Coordinator",
                                      "date": env.st["meta"]["today"], "note": str(note or "")}
    return {"ok": True, "reconciliation_id": rid, "ledger_balance": B.D(gl),
            "difference_ledger_minus_statement": B.D(gl - B.C(statement_balance))}


@tool("Accounting periods (months) and whether each is open or locked.")
def list_periods(env):
    return {"periods": sorted(env.st["periods"].values(), key=lambda p: p["period"]),
            "financial_year_start": B.FY_START}


@tool("Lock a month so nothing more can be posted to it. Months lock in order, and only after they have ended.",
      month=("string", "YYYY-MM", True))
def lock_period(env, month):
    m = str(month)[:7]
    p = env.st["periods"].get(m)
    if not p:
        raise ToolError(f"unknown period {m}")
    if p["status"] == "locked":
        raise ToolError(f"{m} is already locked")
    if any(v["status"] != "locked" for k, v in env.st["periods"].items() if k < m):
        raise ToolError("lock the earlier months first")
    if B.month_end(m) >= env.st["meta"]["today"]:
        raise ToolError(f"{m} has not ended yet")
    p.update({"status": "locked", "locked_by": "Office Coordinator", "locked_on": env.st["meta"]["today"]})
    return {"ok": True, "period": p}
