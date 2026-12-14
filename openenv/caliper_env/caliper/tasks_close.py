"""Month-end close task families (Caliper Close): October 2026 is open and unadjusted; close it.

Grading reads the general ledger, not the agent's words. Each family states the exact change it expects in each
account's balance at 30 Sep, 30 Oct, 31 Oct, 1 Nov and 30 Nov, in cents. Checking several dates pins down the
journal dates (an accrual dated 31 Oct that reverses on 1 Nov passes; one dated 15 Oct or reversed on 30 Nov does
not), and any change to any other account at any month end fails the task. So a plug that forces a balance, a
correct amount on the wrong account, a missing reversal or a double posting all fail, while any set of entries that
leaves the books right passes.

Families can be stacked: each one is a Part (setup, oracle, expected deltas, allowed changes, extra checks), and the
deltas of several parts add up, which is how a full close is graded in one episode (Caliper Pro).
"""
from __future__ import annotations


from . import books as B
from .books import D
from .tasks import T, Task, mentions_any, money_variants
from .tasks_suite import office_msgs, staff_msg

OCT, OCT_END, OCT_30, NOV_1, NOV_END, SEP_END = "2026-10", "2026-10-31", "2026-10-30", "2026-11-01", "2026-11-30", "2026-09-30"
DATES = (SEP_END, OCT_30, OCT_END, NOV_1, NOV_END)
ALWAYS = (SEP_END, OCT_END, NOV_END)


# ---------------------------------------------------------------- expected ledger movements
def keep(code, v):
    """A permanent October entry: the change shows at 31 Oct and stays at 30 Nov."""
    return {(code, OCT_END): v, (code, NOV_END): v}


def pinned(code, oct30=0, nov1=None):
    """Extra dates for an account only one family touches: nothing before 31 Oct (and the 1 Nov position)."""
    out = {(code, OCT_30): oct30}
    if nov1 is not None:
        out[(code, NOV_1)] = nov1
    return out


def merge(*ds):
    out = {}
    for d in ds:
        for k, v in d.items():
            out[k] = out.get(k, 0) + v
    return out


def gl_checks(a, b, expect):
    Ba, Bb = B.balances_at(a, DATES), B.balances_at(b, DATES)
    codes = sorted(set(a["accounts"]) | {c for r in Bb.values() for c in r})
    checks = []
    for code in sorted({c for c, _ in expect}):
        want = {d: v for (c, d), v in expect.items() if c == code}
        got = {d: Bb[d].get(code, 0) - Ba[d].get(code, 0) for d in want}
        label = ", ".join(f"{d[5:]} {D(v):+,.2f}" for d, v in sorted(want.items()))
        checks.append((f"ledger {code} {B.account_name(a, code)}: change {label}", got == want,
                       {d: D(v) for d, v in sorted(got.items())}))
    bad = []
    for code in codes:
        for d in ALWAYS:
            if (code, d) in expect:
                continue
            ch = Bb[d].get(code, 0) - Ba[d].get(code, 0)
            if ch:
                bad.append(f"{code} at {d}: {D(ch):+,.2f}")
    checks.append(("no other ledger balance changed", not bad, bad[:6]))
    return checks


def answer_checks(texts, right, wrong, label):
    """The right amount is stated and no competing candidate is (context figures such as from/to values are fine)."""
    said = mentions_any(texts, money_variants(D(abs(right))))
    rivals = sorted({abs(w) for w in wrong if w and abs(w) != abs(right)})
    hedged = [D(w) for w in rivals if mentions_any(texts, money_variants(D(w)))]
    return [(label, said and not hedged, {"said": said, "also_said": hedged})]


class Part:
    def __init__(self, name, oracle, expect, allow=None, extra=None, info=None, recips=None):
        self.name, self.oracle, self.expect = name, oracle, expect
        self.recips = set(recips or ())
        self.allow = allow or {}
        self.extra = extra or (lambda a, b: [])
        self.info = info or {}


JOURNAL_ALLOW = {"journals": {"created": True, "updated": True}}


def build_task(family, level, prompt, st, parts, more_checks=None, more_allow=None, finish=None, info=None):
    expect = merge(*(p.expect for p in parts))

    def oracle(env):
        T(env, "get_policy_handbook")
        for p in parts:
            p.oracle(env)
        if finish:
            finish(env)

    def spec(a, b):
        checks = []
        for p in parts:
            checks += p.extra(a, b)
        checks += gl_checks(a, b, expect)
        if more_checks:
            checks += more_checks(a, b, expect)
        allow = {}
        for al in [JOURNAL_ALLOW] + [p.allow for p in parts] + ([more_allow] if more_allow else []):
            for tbl, r in al.items():
                o = allow.setdefault(tbl, {"created": [], "updated": {}})
                c = r.get("created")
                if c is not None:
                    o["created"] += c if isinstance(c, list) else [c]
                u = r.get("updated", {})
                if u is True or o["updated"] is True:
                    o["updated"] = True
                else:
                    for k, f in u.items():
                        o["updated"][k] = set(o["updated"].get(k, set())) | set(f)
        return checks, allow, set().union(*(p.recips for p in parts))

    inf = {"customers": set(), "parts": [p.name for p in parts], "expect": {f"{c}@{d}": v for (c, d), v in expect.items()}}
    inf.update(info or {})
    return Task(family, "", level, prompt, st, oracle, spec, inf)


def jl(pairs):
    """[(code, cents debit-positive)] -> post_journal lines."""
    return [{"account_code": c, "debit": D(v)} if v > 0 else {"account_code": c, "credit": D(-v)}
            for c, v in pairs if v]


# ================================================================ depreciation
def part_depreciation(st, R):
    dep = {"721": 0, "731": 0}
    for a in st["fixed_assets"].values():
        dep[a["accumulated_depreciation_account"]] += B.dep_charge(a, OCT)
    tot = dep["721"] + dep["731"]
    expect = merge(keep("416", tot), keep("721", -dep["721"]), keep("731", -dep["731"]), pinned("721"), pinned("731"))

    def oracle(env):
        T(env, "list_fixed_assets")
        T(env, "post_journal", date=OCT_END, narration="Depreciation October 2026",
          lines=jl([("416", tot), ("721", -dep["721"]), ("731", -dep["731"])]))

    return Part("depreciation", oracle, expect)


# ================================================================ prepayments
def part_prepayments(st, R):
    ch = {}
    for p in st["meta"]["prepayments"]:
        v = B.prepay_charge(p, OCT)
        if v:
            ch[p[3]] = ch.get(p[3], 0) + v
    tot = sum(ch.values())
    expect = merge(*(keep(c, v) for c, v in ch.items()), keep("620", -tot), pinned("620"))

    def oracle(env):
        docs = T(env, "list_documents")["documents"]
        T(env, "read_document", doc_id=next(d["id"] for d in docs if d["title"] == "Prepayments register FY2027"))
        T(env, "post_journal", date=OCT_END, narration="Prepayments expensed October 2026",
          lines=jl(sorted(ch.items()) + [("620", -tot)]))

    return Part("prepayments", oracle, expect)


# ================================================================ single families
PROMPTS = {
    "depreciation_run": ["Post October 2026 depreciation from the fixed asset register following the handbook, then "
                         "call finish.", "Depreciation hasn't been run for October. Run it per the handbook and call "
                         "finish."],
    "prepayments_run": ["Expense October's share of the prepayments per the handbook, then call finish.",
                        "Post October 2026's prepayment amortisation following the handbook. Call finish when done."],
}
LEVEL = {"depreciation_run": "L2", "prepayments_run": "L2"}
MAKERS = {"depreciation_run": part_depreciation, "prepayments_run": part_prepayments}


def single(fam):
    def make(st, R):
        p = MAKERS[fam](st, R)
        if p is None:
            return None
        return build_task(fam, LEVEL[fam], R.choice(PROMPTS[fam]), st, [p], info=p.info)
    make.__name__ = f"fam_{fam}"
    return make


# ================================================================ variance question (chat + P&L)
def fam_variance(st, R):
    pair = R.choice([("2026-07", "2026-08"), ("2026-08", "2026-09")])
    up = R.random() < 0.6
    posts = B.postings(st)
    m1 = B.activity(st, pair[0] + "-01", B.month_end(pair[0]), posts)
    m2 = B.activity(st, pair[1] + "-01", B.month_end(pair[1]), posts)
    exp = [c for c, a in st["accounts"].items() if a["type"] in ("expense", "direct_cost")]
    ch = sorted(((m2.get(c, 0) - m1.get(c, 0), c) for c in exp), reverse=up)
    (best, code), (second, _) = ch[0], ch[1]
    if (up and best <= 0) or (not up and best >= 0) or abs(best - second) < 2000:
        return None
    n1, n2 = B.period_name(pair[0]).split()[0], B.period_name(pair[1]).split()[0]
    qid = staff_msg(st, "#office", "EMP2", f"Quick one - which expense account went {'up' if up else 'down'} the most "
                                         f"from {n1} to {n2}, and by how much?", minutes_ago=R.randint(8, 50))
    name = st["accounts"][code]["name"]
    prompt = R.choice(["Answer Greg's question in #office following the handbook, then call finish.",
                       "Greg has asked something in team chat. Answer it per the handbook and call finish."])

    def oracle(env):
        T(env, "read_channel", channel="#office")
        for p in pair:
            T(env, "get_profit_and_loss", date_from=p + "-01", date_to=B.month_end(p))
        T(env, "post_message", channel="#office", reply_to=qid,
          text=f"{name} ({code}) went {'up' if up else 'down'} the most: ${abs(best) / 100:,.2f} "
               f"({n1} to {n2}).")

    def spec(a, b):
        texts = " ".join(m["text"] for m in office_msgs(a, b, "#office", reply_to=qid))
        return ([("reply in the question's thread names the account", name.lower() in texts.lower() or code in texts,
                  texts[:160])] +
                answer_checks(texts, best, [v for v, _ in ch[1:8]], "reply gives the change amount and no rival "
                              "account's change"), {}, set())

    return Task("variance_question", "", "L2", prompt, st, oracle, spec,
                {"customers": set(), "answer": {"account": code, "change": D(abs(best))},
                 "runner_up": D(abs(second)), "thread": qid,
                 "spray": "; ".join(f"{st['accounts'][c]['name']} {'+' if v > 0 else '-'}${abs(v) / 100:,.2f}"
                                    for v, c in ch[:6])})


CLOSE = {fam: single(fam) for fam in MAKERS}
CLOSE["variance_question"] = fam_variance
