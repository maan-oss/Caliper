"""Business rules from the policy handbook, as code. Shared by reference solvers and graders."""
from __future__ import annotations

import datetime as dt

from .world import DAY_END, DAY_START, SLOT, hm, is_business_day, mins, next_business_day, s2d, d2s


def required_licence(st, service_code, callback_of=None):
    lic = st["services"][service_code]["licence_required"]
    if lic == "AS_ORIGINAL":
        if not callback_of or callback_of not in st["jobs"]:
            return "GENERAL"
        return required_licence(st, st["jobs"][callback_of]["service_code"])
    return lic


def tech_can_do(st, tech_id, service_code, zone, callback_of=None):
    t = st["technicians"].get(tech_id)
    return bool(t and t["active"] and zone in t["zones"]
                and required_licence(st, service_code, callback_of) in t["licences"])


def tech_day_jobs(st, tech_id, date, exclude=()):
    return [j for j in st["jobs"].values()
            if j["tech_id"] == tech_id and j["date"] == date and j["status"] == "scheduled" and j["id"] not in exclude]


def tech_on_leave(st, tech_id, date):
    return any(l["tech_id"] == tech_id and l["date_from"] <= date <= l["date_to"] for l in st.get("leave", {}).values())


def tech_free(st, tech_id, date, start, dur, exclude=()):
    if tech_on_leave(st, tech_id, date):
        return False
    jobs = tech_day_jobs(st, tech_id, date, exclude)
    if len(jobs) + 1 > st["technicians"][tech_id]["max_jobs_per_day"]:
        return False
    s, e = start, start + dur
    for j in jobs:
        js = mins(j["start"])
        je = js + j["duration_min"]
        if s < je and js < e:
            return False
    return True


def time_ok(date, start, dur):
    return (is_business_day(s2d(date)) and start >= DAY_START and start + dur <= DAY_END and start % SLOT == 0)


def job_violations(st, job, exclude_self=True):
    """List of policy violations for a scheduled job (empty list = valid)."""
    v = []
    cust = st["customers"].get(job["customer_id"])
    if not cust:
        return ["unknown customer"]
    start = mins(job["start"])
    if not time_ok(job["date"], start, job["duration_min"]):
        v.append("outside working days/hours or off the half-hour grid")
    if not tech_can_do(st, job["tech_id"], job["service_code"], cust["zone"], job.get("callback_of")):
        v.append("technician not qualified for service/zone")
    if tech_on_leave(st, job["tech_id"], job["date"]):
        v.append("technician on leave that day")
    others = tech_day_jobs(st, job["tech_id"], job["date"], exclude=(job["id"],) if exclude_self else ())
    if len(others) + 1 > st["technicians"][job["tech_id"]]["max_jobs_per_day"]:
        v.append("technician over max jobs for the day")
    for j in others:
        js = mins(j["start"])
        if start < js + j["duration_min"] and js < start + job["duration_min"]:
            v.append(f"overlaps {j['id']}")
    return v


def free_qualified_techs(st, service_code, zone, date, start, dur, callback_of=None, exclude=()):
    if not time_ok(date, start, dur):
        return []
    return [t for t in sorted(st["technicians"])
            if tech_can_do(st, t, service_code, zone, callback_of) and tech_free(st, t, date, start, dur, exclude)]


def earliest_slot(st, service_code, zone, from_date, callback_of=None, dur=None, exclude=(),
                  win_start=DAY_START, win_end=DAY_END, max_days=60, same_day_only=False, from_minute=None):
    """Earliest (date, start_minute, [techs]) at or after from_date (and from_minute on that first day)."""
    dur = dur or st["services"][service_code]["duration_min"]
    d = s2d(from_date)
    for i in range(max_days):
        if is_business_day(d):
            first = from_minute if (i == 0 and from_minute is not None) else win_start
            s = max(first, win_start)
            s += (-s) % SLOT
            while s + dur <= min(win_end, DAY_END):
                techs = free_qualified_techs(st, service_code, zone, d2s(d), s, dur, callback_of, exclude)
                if techs:
                    return d2s(d), s, techs
                s += SLOT
        if same_day_only:
            return None
        d += dt.timedelta(days=1)
    return None


def money(x):
    return round(float(x) + 1e-9, 2)


def invoice_outstanding(st, inv):
    credits = sum(c["amount"] for c in st["credit_notes"].values() if c["invoice_id"] == inv["id"])
    return money(inv["total"] - inv["paid"] - credits) if inv["status"] != "void" else 0.0


def days_overdue(st, inv):
    return (s2d(st["meta"]["today"]) - s2d(inv["due"])).days


def has_late_fee(inv):
    return any("late" in l["description"].lower() and "fee" in l["description"].lower() for l in inv["lines"])
