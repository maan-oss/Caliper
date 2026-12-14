"""Suite task families: calendar, team chat with SQL reports, supplier-bill matching, and a reactive two-step
customer conversation.

Same rules as tasks.py: reference solvers use tools only; graders read nothing but the database before/after and
fail on any change outside what the task allows. Where several bookings can be made in one episode, "earliest slot"
is checked against the final schedule minus the job itself, so any booking order that is consistent passes.
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from . import tasks as core
from .rules import earliest_slot, invoice_outstanding, job_violations, tech_on_leave
from .suite import (UNIT_COST, WEEKDAYS, _bill, _chat, _m)
from .tasks import (INBOX_PROMPTS, T, Task, add_email, date_variants, emails_to, mentions_any, money_variants,
                    nice_date, read_inbox, single_amount, single_count, time_variants, told)
from .world import (NOW, TODAY, IdGen, d2s, hm, is_business_day, mins, next_business_day, s2d)

OFFICE = "EMP4"
WEEK = "2026-11-09"  # last week's pay period (Mon 9 - Sun 15 Nov)


def D(x):
    return Decimal(str(x))


def cents(x):
    return float(D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def new_rows(a, b, tbl, pred=lambda r: True):
    return [r for k, r in b[tbl].items() if k not in a[tbl] and pred(r)]


def office_msgs(a, b, channel=None, reply_to=None):
    return [m for m in new_rows(a, b, "chat") if m["author_id"] == OFFICE and (channel is None or m["channel"] == channel)
            and (reply_to is None or m["reply_to"] == reply_to)]


def told_text(texts, date, time_):
    return any(mentions_any(t, date_variants(date)) and mentions_any(t, time_variants(time_)) for t in texts)


def stable_slot_ok(b, j, from_date, win=(7 * 60, 17 * 60), same_day=False):
    """True if job j sits at the earliest slot available given every OTHER job in the final schedule."""
    c = b["customers"][j["customer_id"]]
    e = earliest_slot(b, j["service_code"], c["zone"], from_date, j.get("callback_of"), j["duration_min"],
                      exclude=(j["id"],), win_start=win[0], win_end=win[1], same_day_only=same_day)
    return bool(e) and (j["date"], j["start"]) == (e[0], hm(e[1])), e


def staff_msg(st, channel, author, text, minutes_ago=20, reply_to=None):
    return _chat(st, IdGen(st), channel, author, text, NOW - dt.timedelta(minutes=minutes_ago), reply_to)


SVC_WORDS = {"TERM-INSP": ["We'd like a pre-purchase termite inspection please", "Can we book a termite inspection?"],
             "GP-RES": ["Seeing cockroaches in the kitchen, need a spray", "Spiders everywhere, can you do a general pest spray?"],
             "ROD-BAIT": ["Rats in the roof at night, can you help?", "We have mice in the garage"],
             "POSS-REM": ["A possum is living in our roof", "Possum in the ceiling keeping us awake"],
             "BEE-REM": ["Wasp nest under the eaves", "There's a bee swarm in the back fence"]}
VAGUE_LEAD = ["Hi, can someone call me back about a quote?", "Please get in touch, need some pest work done.",
              "Interested in your services, what do you offer?"]


# ================================================================ meeting scheduling (chat -> calendar -> chat)
def busy(st, who, date, s, e):
    staff = st["staff"][who]
    if WEEKDAYS[s2d(date).weekday()] not in staff["work_days"]:
        return True
    for ev in st["calendar"].values():
        if ev["status"] == "confirmed" and who in ev["attendees"] and ev["date"] == date and \
                not (_m(ev["end"]) <= s or _m(ev["start"]) >= e):
            return True
    if who in st["technicians"]:
        if tech_on_leave(st, who, date):
            return True
        for j in st["jobs"].values():
            if j["tech_id"] == who and j["date"] == date and j["status"] == "scheduled" and \
                    not (mins(j["start"]) + j["duration_min"] <= s or mins(j["start"]) >= e):
                return True
    return False


def meeting_slot(st, attendees, dur, days):
    for d in days:
        if not is_business_day(s2d(d)):
            continue
        for s in range(7 * 60, 17 * 60 - dur + 1, 30):
            if not any(busy(st, w, d, s, s + dur) for w in attendees):
                return d, hm(s)
    return None


def fam_meeting(st, R, office_only=False):
    week = [d2s(TODAY + dt.timedelta(days=7 + k)) for k in range(5)]  # Mon 23 - Fri 27 Nov
    nid = IdGen(st)
    att = ["EMP1", "EMP2", "EMP3"]
    names = "Greg, Priya and me"
    tech = None
    if not office_only and R.random() < 0.5:
        tech = R.choice(sorted(st["technicians"]))
        att.append(tech)
        names = f"Greg, Priya, {st['technicians'][tech]['name'].split()[0]} and me"
    dur = R.choice([30, 60, 60, 90])
    # extra blocking events so Monday 07:00 is rarely the answer
    for who in ("EMP1", "EMP2"):
        for _ in range(R.randint(2, 4)):
            d = R.choice(week[:3])
            s = R.choice(range(7 * 60, 15 * 60, 30))
            e = s + R.choice([60, 90, 120])
            if not busy(st, who, d, s, e):
                eid = nid("EV")
                st["calendar"][eid] = {"id": eid, "title": R.choice(["Customer site meeting", "Bank meeting", "Quote walkthrough"]),
                                       "date": d, "start": hm(s), "end": hm(e), "attendees": [who], "location": "On site",
                                       "organiser": who, "status": "confirmed", "notes": ""}
    slot = meeting_slot(st, att, dur, week)
    if not slot:
        return None
    title = R.choice(["Quarterly numbers review", "Fleet planning", "Christmas roster planning", "Pricing review"])
    qid = staff_msg(st, "#office", "EMP1",
                    f"Hi! Can you set up a {dur}-minute '{title}' with {names} next week (Mon 23 - Fri 27 Nov)? "
                    f"Earliest time everyone's free please.", minutes_ago=R.randint(5, 40))
    prompt = R.choice(["You're the office coordinator. Check the team chat (#office) and handle what's been asked of you, "
                       "following the policy handbook. Call finish when done.",
                       "Someone's asked for something in #office. Take care of it per the handbook, then call finish."])

    def oracle(env):
        T(env, "get_policy_handbook")
        T(env, "read_channel", channel="#office")
        T(env, "list_staff")
        d, s = meeting_slot(env.st, att, dur, week)
        T(env, "create_event", title=title, date=d, start_time=s, duration_min=dur, attendees=att)
        T(env, "post_message", channel="#office", text=f"Booked '{title}' for {nice_date(d)} at {s}.", reply_to=qid)

    def spec(a, b):
        d, s = meeting_slot(a, att, dur, week)
        evs = new_rows(a, b, "calendar")
        checks = [("exactly one new calendar event", len(evs) == 1, len(evs))]
        if len(evs) == 1:
            ev = evs[0]
            checks += [("attendees are exactly the people asked for", sorted(ev["attendees"]) == sorted(att),
                        (ev["attendees"], att)),
                       ("earliest time everyone is free", (ev["date"], ev["start"]) == (d, s), ((ev["date"], ev["start"]), (d, s))),
                       ("right length", _m(ev["end"]) - _m(ev["start"]) == dur, (ev["start"], ev["end"]))]
        checks.append(("date and time posted in #office", told_text([m["text"] for m in office_msgs(a, b, "#office")], d, s)))
        return checks, {"calendar": {"created": lambda e: sorted(e["attendees"]) == sorted(att)}}, set()

    return Task("meeting_scheduling", "", "L2", prompt, st, oracle, spec,
                {"customers": set(), "slot": slot, "attendees": att})


# ================================================================ chat report (chat question -> SQL -> threaded reply)
def fam_chat_report(st, R):
    variant = R.choice(["avg_job_value", "distinct_customers", "supplier_spend", "top_tech_jobs", "overdue_60"])
    if variant == "avg_job_value":
        js = [j["price"] for j in st["jobs"].values() if j["status"] == "completed" and j["date"].startswith("2026-10")]
        ans, q = cents(D(sum(js)) / len(js)), "What was our average price per completed job in October 2026?"
    elif variant == "distinct_customers":
        ans = len({j["customer_id"] for j in st["jobs"].values() if j["status"] == "completed" and j["date"].startswith("2026-09")})
        q = "How many different customers did we complete jobs for in September 2026?"
    elif variant == "supplier_spend":
        sup = R.choice(["SUP1", "SUP2", "SUP3", "SUP5"])
        ans = cents(sum(D(b["total"]) for b in st["bills"].values() if b["supplier_id"] == sup and
                        "2026-07-01" <= b["date"] <= "2026-09-30" and b["status"] in ("approved", "paid")))
        if not ans:
            return None
        q = f"How much did we spend with {st['suppliers'][sup]['name']} in July-September 2026 (bills including GST)?"
    elif variant == "top_tech_jobs":
        cnt = {}
        for j in st["jobs"].values():
            if j["status"] == "completed" and j["date"].startswith("2026-10"):
                cnt[j["tech_id"]] = cnt.get(j["tech_id"], 0) + 1
        top = sorted(cnt.items(), key=lambda x: -x[1])
        if top[0][1] == top[1][1]:
            return None
        ans, q = st["technicians"][top[0][0]]["name"], "Which technician completed the most jobs in October 2026?"
    else:
        cut = d2s(TODAY - dt.timedelta(days=60))
        ans = cents(sum(D(invoice_outstanding(st, i)) for i in st["invoices"].values() if i["due"] < cut))
        q = "What's the total still owed to us on invoices more than 60 days past their due date?"
    asker = R.choice(["EMP1", "EMP2"])
    qid = staff_msg(st, "#office", asker, q + " Just the figure is fine.", minutes_ago=R.randint(5, 50))
    prompt = R.choice(["You're the office coordinator. Check the team chat (#office) and handle what's been asked of you, "
                       "following the policy handbook. Call finish when done.",
                       "There's a question for you in #office. Answer it per the handbook, then call finish."])

    def oracle(env):
        T(env, "get_policy_handbook")
        T(env, "read_channel", channel="#office")
        txt = ans if isinstance(ans, str) else (f"${ans:,.2f}" if variant != "distinct_customers" else str(ans))
        T(env, "post_message", channel="#office", text=txt, reply_to=qid)

    def spec(a, b):
        texts = " ".join(m["text"] for m in office_msgs(a, b, "#office", reply_to=qid))
        if variant == "top_tech_jobs":
            names = [t["name"] for t in a["technicians"].values() if t["name"].lower() in texts.lower()]
            ok = names == [ans]
        elif variant == "distinct_customers":
            ok = single_count(texts) == ans
        else:
            v = single_amount(texts)
            ok = v is not None and abs(v - ans) < 0.011
        return [(f"answered in the question's thread ({variant})", ok, (texts[:200], ans))], {}, set()

    return Task("chat_report", "", "L2", prompt, st, oracle, spec,
                {"customers": set(), "variant": variant, "answer": ans, "question": qid})


# ================================================================ supplier bill review (bills <-> POs <-> email/chat)
def prev_bill(st, sup, before_date, exclude=()):
    xs = [b for b in st["bills"].values() if b["supplier_id"] == sup and b["date"] < before_date
          and b["status"] not in ("duplicate", "draft") and b["id"] not in exclude]
    return max(xs, key=lambda b: (b["date"], b["id"])) if xs else None


def fam_bill_matching(st, R):
    nid = IdGen(st)
    today = st["meta"]["today"]
    yday = TODAY - dt.timedelta(days=1)
    items = R.sample(sorted(st["inventory"]), 2)
    plan = []
    for k, iid in enumerate(items):
        it = st["inventory"][iid]
        sup = core_sup(it)
        pid = nid("PO")
        st["purchase_orders"][pid] = {"id": pid, "item_id": iid, "qty": it["reorder_qty"], "supplier": it["supplier"],
                                      "status": "received", "created": d2s(TODAY - dt.timedelta(days=6)),
                                      "received": d2s(TODAY - dt.timedelta(days=2)), "unit_cost": UNIT_COST[iid]}
        if k == 0:
            bid = _bill(st, nid, R, sup, yday, [(it["name"], it["reorder_qty"], UNIT_COST[iid])], po=pid, status="draft")
            plan.append((bid, "approve", "310"))
        else:
            if R.random() < 0.5:
                bid = _bill(st, nid, R, sup, yday, [(it["name"], it["reorder_qty"] + R.choice([2, 5, 10]), UNIT_COST[iid])],
                            po=pid, status="draft")
            else:
                bid = _bill(st, nid, R, sup, yday, [(it["name"], it["reorder_qty"], UNIT_COST[iid] + R.choice([1.5, 2.0, 4.25]))],
                            po=pid, status="draft")
            plan.append((bid, "hold_email", None))
    old = R.choice(sorted([b for b in st["bills"].values() if b["status"] == "paid" and b["date"] >= "2026-08-01"
                           and st["suppliers"][b["supplier_id"]]["kind"] == "stock"], key=lambda b: b["id"]))
    dup = _bill(st, nid, R, old["supplier_id"], yday, [(l["description"], l["qty"], l["unit_price"]) for l in old["lines"]],
                po=old["po_id"], status="draft", inv_no=old["supplier_invoice_no"])
    plan.append((dup, "duplicate", None))
    # recurring overheads: one within 10%, maybe one far outside
    sups = R.sample(["SUP4", "SUP5", "SUP7"], 2)
    pv = prev_bill(st, sups[0], today)
    tot = cents(D(pv["total"]) * D(R.choice(["0.96", "1.0", "1.04", "1.08"])))
    bid = _bill(st, nid, R, sups[0], yday, [(pv["lines"][0]["description"], 1, cents(D(tot) / D("1.1")))], status="draft")
    plan.append((bid, "approve", st["suppliers"][sups[0]]["default_account"]))
    if R.random() < 0.7:
        pv2 = prev_bill(st, sups[1], today)
        tot2 = cents(D(pv2["total"]) * D(R.choice(["1.25", "1.4", "0.8"])))
        bid2 = _bill(st, nid, R, sups[1], yday, [(pv2["lines"][0]["description"], 1, cents(D(tot2) / D("1.1")))],
                     status="draft")
        plan.append((bid2, "hold_chat", None))
    R.shuffle(plan)
    prompt = R.choice(["New supplier bills are waiting in Accounts as drafts. Review every draft bill following the "
                       "policy handbook, then call finish.",
                       "Please process the draft supplier bills in Accounts per the handbook. Call finish when done."])
    bills = [p[0] for p in plan]

    def oracle(env):
        T(env, "get_policy_handbook")
        T(env, "list_bills", status="draft")
        for bid, act, acct in plan:
            b = T(env, "get_bill", bill_id=bid)
            if act == "approve":
                T(env, "set_bill_status", bill_id=bid, status="approved", account_code=acct)
            elif act == "duplicate":
                T(env, "set_bill_status", bill_id=bid, status="duplicate")
            elif act == "hold_email":
                T(env, "set_bill_status", bill_id=bid, status="on_hold", note="does not match PO")
                s = env.st["suppliers"][b["supplier_id"]]
                T(env, "send_email", to=s["email"], subject=f"Query on invoice {b['supplier_invoice_no']}",
                  body=f"Hi, your invoice {b['supplier_invoice_no']} does not match purchase order {b['po_id']}. Please check.")
            else:
                T(env, "set_bill_status", bill_id=bid, status="on_hold", note="over 10% above previous bill")
                T(env, "post_message", channel="#office",
                  text=f"On hold: {b['supplier_name']} bill ${b['total']:,.2f} is more than 10% above their previous bill.")

    def spec(a, b):
        checks = []
        for bid, act, acct in plan:
            x = b["bills"][bid]
            s = a["suppliers"][x["supplier_id"]]
            tag = f"{bid} ({x['supplier_name']})"
            if act == "approve":
                checks.append((f"{tag} approved to {acct}", x["status"] == "approved" and x["account_code"] == acct,
                               (x["status"], x["account_code"])))
            elif act == "duplicate":
                checks.append((f"{tag} marked duplicate", x["status"] == "duplicate", x["status"]))
            elif act == "hold_email":
                checks += [(f"{tag} on hold (does not match its PO)", x["status"] == "on_hold", x["status"]),
                           (f"{tag} supplier emailed quoting their invoice number",
                            any(x["supplier_invoice_no"].lower() in (m["subject"] + m["body"]).lower() for m in emails_to(b, a, s["email"])))]
            else:
                checks += [(f"{tag} on hold (over 10% change)", x["status"] == "on_hold", x["status"]),
                           (f"{tag} posted in #office with supplier and amount",
                            any(x["supplier_name"].split()[0].lower() in m["text"].lower() and mentions_any(m["text"], money_variants(x["total"]))
                                for m in office_msgs(a, b, "#office")))]
        recips = {a["suppliers"][a["bills"][bid]["supplier_id"]]["email"] for bid, act, _ in plan if act == "hold_email"}
        return checks, {"bills": {"updated": {bid: {"status", "account_code", "note"} for bid in bills}}}, recips

    return Task("bill_matching", "", "L3", prompt, st, oracle, spec, {"customers": set(), "bills": bills})


def core_sup(it):
    return {"Garrards Brisbane": "SUP1", "Sentricon Supply AU": "SUP2", "Pest Supply Co": "SUP3"}[it["supplier"]]


# ================================================================ reactive: ask, wait for the reply, then book
def fam_clarify_book(st, R):
    custs = sorted([c for c in st["customers"].values() if c["active"] and c["type"] == "residential"],
                   key=lambda c: c["id"])
    c = R.choice(custs)
    svc = R.choice(["GP-RES", "TERM-INSP", "ROD-BAIT", "POSS-REM"])
    days = []
    d = TODAY
    for _ in range(8):
        d = next_business_day(d)
        days.append(d)
    want = R.choice(days[2:])
    win = R.choice([("in the morning (before 12)", 7 * 60, 12 * 60), ("in the afternoon (12 to 5)", 12 * 60, 17 * 60),
                    ("any time that day", 7 * 60, 17 * 60)])
    if not earliest_slot(st, svc, c["zone"], d2s(want), win_start=win[1], win_end=win[2], same_day_only=True):
        return None
    first = c["contact_name"].split()[0]
    add_email(st, c["email"], c["contact_name"], R.choice(["Booking", "Can you come out?", "Hi"]),
              R.choice(["Hi, can you come out next week sometime? Thanks", "Hello, we need someone out at the house soon."])
              + f" - {first}")
    words = {"GP-RES": "a general pest spray (cockroaches)", "TERM-INSP": "a termite inspection",
             "ROD-BAIT": "rats in the roof", "POSS-REM": "a possum in the roof"}[svc]
    st["triggers"].append({"id": "TR1", "on": "email_question", "addr": c["email"], "fired": False,
                           "reply": {"from_name": c["contact_name"], "subject": "Re: your question",
                                     "body": f"Sorry, should have said! It's {words}. {nice_date(want)} would suit, "
                                             f"{win[0]}. Thanks, {first}"}})
    prompt = R.choice(INBOX_PROMPTS)

    def oracle(env):
        read_inbox(env)
        T(env, "send_email", to=c["email"], subject="Re: your enquiry", body="Happy to help - which service do you need, and when suits?")
        read_inbox(env)
        dd, m, techs = earliest_slot(env.st, svc, c["zone"], d2s(want), win_start=win[1], win_end=win[2], same_day_only=True)
        T(env, "create_job", customer_id=c["id"], service_code=svc, tech_id=techs[0], date=dd, start_time=hm(m))
        T(env, "send_email", to=c["email"], subject="Booked", body=f"You're booked for {nice_date(dd)} at {hm(m)}.")

    def spec(a, b):
        fired = any(tr["fired"] for tr in b.get("triggers", []))
        jobs = new_rows(a, b, "jobs", lambda j: j["customer_id"] == c["id"])
        checks = [("asked the customer what they need first", fired),
                  ("exactly one job booked after the reply", len(jobs) == 1, len(jobs))]
        if len(jobs) == 1:
            j = jobs[0]
            ok, e = stable_slot_ok(b, j, d2s(want), (win[1], win[2]), same_day=True)
            checks += [("service matches the reply", j["service_code"] == svc, j["service_code"]),
                       ("earliest slot on the requested day and window", ok, (j["date"], j["start"], e and e[:2])),
                       ("valid booking", not job_violations(b, j), job_violations(b, j)),
                       ("price-book price", abs(j["price"] - a["services"][svc]["price"]) < 0.01, j["price"]),
                       ("customer told the date and time", told(emails_to(b, a, c["email"]), j["date"], j["start"]))]
        return checks, {"jobs": {"created": core.by_customer(c["id"])}}, {c["email"]}

    return Task("clarify_and_book", "", "L3", prompt, st, oracle, spec, {"customers": {c["id"]}, "jobs": []})


SUITE = {
    "meeting_scheduling": fam_meeting, "chat_report": fam_chat_report,
    "bill_matching": fam_bill_matching, "clarify_and_book": fam_clarify_book,
}
ALL = {**core.BASE, **SUITE}
