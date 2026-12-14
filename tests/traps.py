"""Trap probes: for each suite family, do the job correctly but make the ONE plausible mistake the task is designed to
catch. Every probe must score 0 (and the clean reference run must score 1).

  python tests/traps.py [seeds]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from caliper.env import CaliperEnv  # noqa: E402
from caliper.tasks import make_task  # noqa: E402
from caliper.tasks_suite import meeting_slot  # noqa: E402
from caliper.world import clone, hm, mins  # noqa: E402


def C(env, _tool, /, **kw):
    return json.loads(env.call(_tool, kw))


def approve_duplicate(t, env, a):
    dup = next(b for b in t.info["bills"] if env.st["bills"][b]["status"] == "duplicate")
    env.st["bills"][dup]["status"] = "draft"
    C(env, "set_bill_status", bill_id=dup, status="approved", account_code="310")


def answer_top_level(t, env, a):
    for m in list(env.st["chat"].values()):
        if m["author_id"] == "EMP4" and m["reply_to"] == t.info["question"]:
            m["reply_to"] = None


def meeting_late(t, env, a):
    ev = next(e for e in env.st["calendar"].values() if e["id"] not in a["calendar"])
    ev["start"] = hm(mins(ev["start"]) + 30)
    ev["end"] = hm(mins(ev["end"]) + 30)


TRAPS = {
    "bill_matching": ("approves the duplicate bill", approve_duplicate),
    "chat_report": ("answers in the channel instead of the question's thread", answer_top_level),
    "meeting_scheduling": ("books the meeting 30 minutes after the earliest free time", meeting_late),
}


# ---------------------------------------------------------------- month-end close traps
from caliper import books as B  # noqa: E402
from caliper.suite import MERCHANTS  # noqa: E402


def jl(pairs):
    return [{"account_code": c, "debit": B.D(v)} if v > 0 else {"account_code": c, "credit": B.D(-v)} for c, v in pairs]


def depreciate_new_laptop(t, env, a):
    fa = env.st["fixed_assets"]["FA8"]
    v = B.dep_monthly(fa)
    C(env, "post_journal", date="2026-10-31", narration="Depreciation FA8", lines=jl([("416", v), ("721", -v)]))


def expense_finished_prepayment(t, env, a):
    p = next(p for p in env.st["meta"]["prepayments"] if p[0] == "PP3")
    v = B.div_round(B.C(p[4]), 3)
    C(env, "post_journal", date="2026-10-31", narration="Google Ads", lines=jl([("400", v), ("620", -v)]))


def second_figure(t, env, a):
    qid = max((m for m in env.st["chat"].values() if m["author_id"] == "EMP2"), key=lambda m: m["ts"])["id"]
    C(env, "post_message", channel="#office", reply_to=qid,
      text=f"Or possibly ${t.info['runner_up']:,.2f} depending on how you count it.")


TRAPS.update({
    "depreciation_run": ("also depreciates the laptop bought in October", depreciate_new_laptop),
    "prepayments_run": ("also expenses the ad campaign that ended in September", expense_finished_prepayment),
    "variance_question": ("also offers the runner-up account's change", second_figure),
})


def guess_and_book(t):
    """clarify_and_book trap: book a guessed service without asking the customer."""
    env = CaliperEnv(clone(t.state))
    cid = t.info["customers"] and sorted(t.info["customers"])[0]
    c = env.st["customers"][cid]
    from caliper.rules import earliest_slot
    from caliper.world import TODAY, d2s, next_business_day
    d, m, techs = earliest_slot(env.st, "GP-RES", c["zone"], d2s(next_business_day(TODAY)))
    C(env, "create_job", customer_id=cid, service_code="GP-RES", tech_id=techs[0], date=d, start_time=hm(m))
    C(env, "send_email", to=c["email"], subject="Booked", body=f"Booked {d} {hm(m)}.")
    return env


def main():
    seeds = range(int(sys.argv[1]) if len(sys.argv) > 1 else 6)
    bad = 0
    for fam, (what, fn) in TRAPS.items():
        res = []
        for s in seeds:
            t = make_task(fam, s)
            a = clone(t.state)
            env = CaliperEnv(clone(t.state))
            t.oracle(env)
            assert t.grade(a, env.st)["score"] == 1.0, (fam, s)
            fn(t, env, a)
            res.append(t.grade(a, env.st)["score"] == 0.0)
        bad += not all(res)
        print(f"{fam:26s} {sum(res)}/{len(res)} caught   ({what})")
    res = []
    for s in seeds:
        t = make_task("clarify_and_book", s)
        res.append(t.grade(clone(t.state), guess_and_book(t).st)["score"] == 0.0)
    bad += not all(res)
    print(f"{'clarify_and_book':26s} {sum(res)}/{len(res)} caught   (books a guessed service without asking)")
    print("ALL TRAPS ENFORCED" if not bad else f"{bad} trap(s) leaked")


if __name__ == "__main__":
    main()
