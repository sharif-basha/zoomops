"""Data for the Zoom Control Room page (operations dashboard inside Frappe Desk).

Same questions as the Superset Control Room, answered from the live MariaDB data:
what is running now, what starts next, how today is going against plan, which
sessions need attention, and who attended for how long.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta

import frappe
from frappe.utils import add_to_date, cint, flt, get_datetime, getdate, now_datetime

from zoomops.live_board import get_live_board
from zoomops.utils import participant_identity

DELETED = ("Deleted", "Deleted Remotely")
LATE_MIN = 10
OVERRUN_MIN = 10
LOW_ATTENDANCE = 50
PARTICIPANT_LOG_LIMIT = 500


def _d(value):
    return get_datetime(value) if value else None


def _mins(a, b):
    return round((b - a).total_seconds() / 60, 1) if a and b else None


def _s(value):
    return str(value) if value else None


@frappe.whitelist()
def get_control_room(zoom_account=None, event_type=None, host=None, from_date=None, to_date=None):
    now = now_datetime()
    today = now.date()
    from_date = getdate(from_date) if from_date else today - timedelta(days=6)
    to_date = getdate(to_date) if to_date else today
    if to_date < from_date:
        from_date, to_date = to_date, from_date
    period_start = datetime.combine(from_date, time.min)
    period_end = datetime.combine(to_date, time.min) + timedelta(days=1)
    today_start = datetime.combine(today, time.min)
    window_start = min(period_start, today_start) - timedelta(days=1)
    window_end = max(period_end, now + timedelta(days=8))

    base = []
    if zoom_account:
        base.append(["zoom_account", "=", zoom_account])
    if host:
        base.append(["host", "=", host])
    meeting_filters = base + ([["event_type", "=", event_type]] if event_type else [])

    hosts = {h.name: h.display_name or h.email for h in frappe.get_all("Meeting Host", fields=["name", "display_name", "email"])}

    m_fields = ["name", "event_type", "topic", "zoom_account", "host", "meeting_type", "start_time", "end_time",
                "duration", "sync_status", "zoom_status", "join_url", "registrants_total", "source"]
    meetings = frappe.get_list(
        "Online Meeting",
        filters=meeting_filters + [["start_time", ">=", window_start], ["start_time", "<", window_end]],
        fields=m_fields, limit_page_length=0,
    )
    # sessions Zoom reports as running, even if scheduled outside the window
    meetings += frappe.get_list(
        "Online Meeting", filters=meeting_filters + [["zoom_status", "=", "started"], ["start_time", "<", window_start]],
        fields=m_fields, limit_page_length=0,
    )
    m_by_name = {m.name: m for m in meetings}

    inst_filters = base + ([["event_type", "=", event_type]] if event_type else [])
    i_fields = ["name", "event_type", "topic", "zoom_account", "host", "zoom_meeting", "status", "actual_start",
                "actual_end", "duration_min", "unique_participants", "peak_concurrency", "avg_attendance_percent",
                "avg_attendance_minutes", "late_joiners", "start_delay_minutes", "registrants_approved",
                "registrants_attended"]
    instances = frappe.get_list(
        "Meeting Instance",
        filters=inst_filters + [["actual_start", ">=", window_start], ["actual_start", "<", window_end]],
        fields=i_fields, limit_page_length=0,
    )
    instances += frappe.get_list("Meeting Instance", filters=inst_filters + [["status", "=", "Live"],
                                 ["actual_start", "<", window_start]], fields=i_fields, limit_page_length=0)
    missing = list({i.zoom_meeting for i in instances if i.zoom_meeting and i.zoom_meeting not in m_by_name})
    if missing:
        for m in frappe.get_list("Online Meeting", filters=[["name", "in", missing]], fields=m_fields, limit_page_length=0):
            m_by_name[m.name] = m

    # ---------------------------------------------------------------- run sheet rows
    rows = []
    ran_on = set()
    for i in instances:
        m = m_by_name.get(i.zoom_meeting) or frappe._dict()
        a_start, a_end = _d(i.actual_start), _d(i.actual_end)
        same_day = m.start_time and a_start and _d(m.start_time).date() == a_start.date()
        live = i.status == "Live"
        actual_min = _mins(a_start, now) if live else flt(i.duration_min)
        planned_min = flt(m.duration) or None
        overrun = round(max(actual_min - planned_min, 0), 1) if (planned_min and not live and actual_min is not None) else None
        rows.append(frappe._dict(
            session=i.zoom_meeting, run=i.name, event_type=i.event_type or "Meeting", account=i.zoom_account,
            host=hosts.get(i.host, i.host), host_id=i.host, topic=i.topic or m.topic,
            planned_start=_d(m.start_time) if same_day else None, planned_end=_d(m.end_time) if same_day else None,
            planned_min=planned_min, actual_start=a_start, actual_end=a_end, actual_min=actual_min,
            delay=i.start_delay_minutes if i.start_delay_minutes is not None else None, overrun=overrun,
            status="Running" if live else "Completed", attendees=cint(i.unique_participants),
            peak=cint(i.peak_concurrency), attendance=flt(i.avg_attendance_percent) if i.avg_attendance_percent else None,
            avg_minutes=flt(i.avg_attendance_minutes) if i.avg_attendance_minutes else None,
            late_joiners=cint(i.late_joiners), registrants=cint(i.registrants_approved),
            registrants_attended=cint(i.registrants_attended), sync_status=m.sync_status, join_url=m.join_url,
            activity_at=a_start,
        ))
        if i.zoom_meeting and a_start:
            ran_on.add((i.zoom_meeting, a_start.date()))

    for m in meetings:
        start, end = _d(m.start_time), _d(m.end_time)
        if not start or m.sync_status == "Completed" or (m.name, start.date()) in ran_on:
            continue
        if m.sync_status in DELETED:
            status = "Cancelled"
        elif m.zoom_status == "started":
            status = "Running"
        elif start > now:
            status = "Upcoming"
        elif end and end > now:
            status = "Due now"
        elif end and (now - end) < timedelta(hours=24):
            status = "Awaiting Zoom report"
        else:
            status = "Not held"
        rows.append(frappe._dict(
            session=m.name, run=None, event_type=m.event_type or "Meeting", account=m.zoom_account,
            host=hosts.get(m.host, m.host), host_id=m.host, topic=m.topic, planned_start=start, planned_end=end,
            planned_min=flt(m.duration) or None, actual_start=None, actual_end=None,
            actual_min=_mins(start, now) if status == "Running" else None, delay=None, overrun=None, status=status,
            attendees=None, peak=None, attendance=None, avg_minutes=None, late_joiners=None,
            registrants=cint(m.registrants_total) or None, registrants_attended=None, sync_status=m.sync_status,
            join_url=m.join_url, activity_at=start,
        ))

    for r in rows:
        issues = []
        if r.status == "Not held":
            issues.append("Not held")
        if r.status == "Due now":
            issues.append("Should be running")
        if r.delay is not None and r.delay > LATE_MIN:
            issues.append("Late start")
        if r.overrun is not None and r.overrun > OVERRUN_MIN:
            issues.append("Overran")
        if r.status == "Completed" and not r.attendees:
            issues.append("No attendees")
        if r.status == "Completed" and r.attendees and r.attendance is not None and r.attendance < LOW_ATTENDANCE:
            issues.append("Low attendance")
        if r.sync_status in ("Failed", "Conflict"):
            issues.append("Sync problem")
        r.issues = ", ".join(issues)
        r.running_min = _mins(r.actual_start or r.planned_start, now) if r.status == "Running" else None

    def in_period(r):
        return r.activity_at and period_start <= r.activity_at < period_end

    today_rows = [r for r in rows if r.activity_at and r.activity_at.date() == today]
    period_rows = [r for r in rows if in_period(r)]

    # ---------------------------------------------------------------- participants
    run_ids = {r.run for r in rows if r.run}
    inst_by_name = {i.name: i for i in instances}
    sessions = []
    if run_ids:
        p_start = min(period_start, today_start)
        for chunk in _chunks(list(run_ids), 500):
            sessions += frappe.get_list(
                "Meeting Participant Session",
                filters=[["meeting_instance", "in", chunk], ["join_time", ">=", p_start]],
                fields=["name", "meeting_instance", "display_name", "user_email", "registrant_id",
                        "participant_user_id", "join_time", "leave_time", "duration_sec", "internal_user"],
                limit_page_length=0,
            )
    people_rows = []
    for s in sessions:
        i = inst_by_name.get(s.meeting_instance)
        if not i:
            continue
        join, leave = _d(s.join_time), _d(s.leave_time)
        minutes = round(((now - join).total_seconds() if (join and not leave) else cint(s.duration_sec)) / 60, 1)
        a_start, a_end = _d(i.actual_start), _d(i.actual_end)
        length = _mins(a_start, now) if i.status == "Live" else flt(i.duration_min)
        people_rows.append(frappe._dict(
            person=participant_identity(s), name=s.display_name or s.user_email or "Unknown", email=s.user_email or "",
            audience="Internal" if s.internal_user else "External", topic=i.topic, account=i.zoom_account,
            run=i.name, joined=join, left=leave, minutes=minutes,
            pct=round(min(minutes / length * 100, 100), 1) if length else None,
            late=1 if (a_start and join and (join - a_start).total_seconds() > 300) else 0,
            early=1 if (a_end and leave and (a_end - leave).total_seconds() > 300) else 0,
            in_now=1 if (not leave and i.status == "Live") else 0,
        ))
    period_people = [p for p in people_rows if p.joined and period_start <= p.joined < period_end]
    today_people = [p for p in people_rows if p.joined and p.joined.date() == today]

    # ---------------------------------------------------------------- accounts right now
    acc_filters = [["zoom_account", "=", zoom_account]] if zoom_account else []
    accounts = {}
    for a in frappe.get_list("Meeting Account", filters=([["name", "=", zoom_account]] if zoom_account else []) + [["enabled", "=", 1]],
                             fields=["name", "color", "auth_status"], order_by="name asc"):
        accounts[a.name] = frappe._dict(account=a.name, color=a.color or "#2D8CFF", auth=a.auth_status, busy=0,
                                        today=0, next_start=None, next_topic=None, next7=0, problems=0, pending=0)
    for m in meetings:
        a = accounts.get(m.zoom_account)
        start, end = _d(m.start_time), _d(m.end_time)
        if not a or not start or m.sync_status in DELETED:
            continue
        if m.zoom_status == "started" or (start <= now and end and end > now):
            a.busy += 1
        if start.date() == today:
            a.today += 1
        if start > now:
            if not a.next_start or start < a.next_start:
                a.next_start, a.next_topic = start, m.topic
            if start < now + timedelta(days=7):
                a.next7 += 1
    for row in frappe.get_list("Online Meeting", filters=acc_filters + [["sync_status", "in", ["Failed", "Conflict", "Pending"]]],
                               fields=["zoom_account", "sync_status"], limit_page_length=0):
        a = accounts.get(row.zoom_account)
        if a:
            if row.sync_status == "Pending":
                a.pending += 1
            else:
                a.problems += 1

    # ---------------------------------------------------------------- period aggregates
    days = [(from_date + timedelta(days=n)) for n in range((to_date - from_date).days + 1)]
    outcome = {s: defaultdict(int) for s in ("Completed", "Not held", "Cancelled")}
    planned_h, delivered_h = defaultdict(float), defaultdict(float)
    for r in period_rows:
        d = r.activity_at.date()
        if r.status in outcome:
            outcome[r.status][d] += 1
        if r.status != "Cancelled":
            planned_h[d] += flt(r.planned_min) / 60
        if r.status in ("Completed", "Running"):
            delivered_h[d] += flt(r.actual_min) / 60

    buckets = ["under 5 min", "5-15 min", "15-30 min", "30-60 min", "60+ min"]
    bucket_counts = defaultdict(int)
    for p in period_people:
        m = p.minutes
        b = buckets[0] if m < 5 else buckets[1] if m < 15 else buckets[2] if m < 30 else buckets[3] if m < 60 else buckets[4]
        bucket_counts[b] += 1
    audience = defaultdict(set)
    for p in period_people:
        audience[p.audience].add(p.person)

    behaviour = defaultdict(lambda: {"people": set(), "late": 0, "early": 0, "minutes": [], "pct": []})
    for p in period_people:
        b = behaviour[(p.topic, p.account)]
        b["people"].add(p.person)
        b["late"] += p.late
        b["early"] += p.early
        b["minutes"].append(p.minutes)
        if p.pct is not None:
            b["pct"].append(p.pct)

    def scorecard(key_fn):
        out = defaultdict(lambda: {"planned": 0, "completed": 0, "not_held": 0, "cancelled": 0, "delays": [],
                                   "overruns": [], "attendees": [], "attendance": [], "hours": 0.0})
        for r in period_rows:
            s = out[key_fn(r)]
            if r.status != "Cancelled":
                s["planned"] += 1
            if r.status == "Completed":
                s["completed"] += 1
                s["attendees"].append(r.attendees or 0)
                if r.attendance is not None:
                    s["attendance"].append(r.attendance)
                if r.overrun is not None:
                    s["overruns"].append(r.overrun)
            if r.status == "Not held":
                s["not_held"] += 1
            if r.status == "Cancelled":
                s["cancelled"] += 1
            if r.delay is not None:
                s["delays"].append(r.delay)
            if r.status in ("Completed", "Running"):
                s["hours"] += flt(r.actual_min) / 60
        result = []
        for key, s in out.items():
            held_base = s["completed"] + s["not_held"]
            result.append({
                "key": key, "planned": s["planned"], "completed": s["completed"], "not_held": s["not_held"],
                "cancelled": s["cancelled"],
                "held_pct": round(100 * s["completed"] / held_base, 1) if held_base else None,
                "on_time_pct": round(100 * len([d for d in s["delays"] if d <= 5]) / len(s["delays"]), 1) if s["delays"] else None,
                "avg_delay": round(sum(s["delays"]) / len(s["delays"]), 1) if s["delays"] else None,
                "avg_overrun": round(sum(s["overruns"]) / len(s["overruns"]), 1) if s["overruns"] else None,
                "avg_attendees": round(sum(s["attendees"]) / len(s["attendees"]), 1) if s["attendees"] else None,
                "attendance": round(sum(s["attendance"]) / len(s["attendance"]), 1) if s["attendance"] else None,
                "hours": round(s["hours"], 1),
            })
        return sorted(result, key=lambda x: -x["hours"])

    def row_out(r):
        return {k: (_s(v) if isinstance(v, datetime) else v) for k, v in r.items()}

    def people_out(p):
        return {k: (_s(v) if isinstance(v, datetime) else v) for k, v in p.items() if k != "person"}

    timeline = _timeline(accounts, zoom_account, event_type, host, hosts)

    order = {"Running": 0, "Due now": 1, "Upcoming": 2, "Awaiting Zoom report": 3, "Completed": 4, "Not held": 5, "Cancelled": 6}
    return {
        "now": _s(now.replace(microsecond=0)),
        "period": {"from": str(from_date), "to": str(to_date)},
        "kpis": {
            "planned_today": len([r for r in today_rows if r.status != "Cancelled"]),
            "running": len([r for r in rows if r.status == "Running"]),
            "completed_today": len([r for r in today_rows if r.status == "Completed"]),
            "missed_today": len([r for r in today_rows if r.status in ("Not held", "Due now")]),
            "people_today": len({p.person for p in today_people}),
            "hours_today": round(sum(flt(r.actual_min) for r in today_rows if r.status in ("Completed", "Running")) / 60, 1),
            "in_meetings_now": sum(p.in_now for p in people_rows),
        },
        "running": [row_out(r) for r in sorted([r for r in rows if r.status == "Running"], key=lambda r: -(r.running_min or 0))],
        "next": [row_out(r) for r in sorted([r for r in rows if r.status == "Upcoming" and r.planned_start
                                            and r.planned_start < now + timedelta(hours=2)], key=lambda r: r.planned_start)],
        "today": [row_out(r) for r in sorted(today_rows, key=lambda r: (r.activity_at, order.get(r.status, 9)))],
        "accounts": [{**a, "next_start": _s(a.next_start)} for a in accounts.values()],
        "timeline": timeline,
        "issues": [row_out(r) for r in sorted([r for r in period_rows if r.issues], key=lambda r: r.activity_at, reverse=True)],
        "outcome_by_day": {"labels": [d.strftime("%d %b") for d in days],
                           "series": {k: [v.get(d, 0) for d in days] for k, v in outcome.items()}},
        "hours_by_day": {"labels": [d.strftime("%d %b") for d in days],
                         "planned": [round(planned_h.get(d, 0), 1) for d in days],
                         "delivered": [round(delivered_h.get(d, 0), 1) for d in days]},
        "time_buckets": {"labels": buckets, "values": [bucket_counts.get(b, 0) for b in buckets]},
        "audience": {k: len(v) for k, v in audience.items()},
        "behaviour": sorted([{"topic": k[0], "account": k[1], "people": len(v["people"]), "late": v["late"],
                              "early": v["early"],
                              "avg_minutes": round(sum(v["minutes"]) / len(v["minutes"]), 1) if v["minutes"] else None,
                              "avg_pct": round(sum(v["pct"]) / len(v["pct"]), 1) if v["pct"] else None}
                             for k, v in behaviour.items()], key=lambda x: -x["people"])[:50],
        "completed": [row_out(r) for r in sorted([r for r in period_rows if r.status == "Completed"],
                                                 key=lambda r: r.actual_start, reverse=True)],
        "account_scorecard": scorecard(lambda r: r.account),
        "host_scorecard": scorecard(lambda r: f"{r.host or ''} · {r.account or ''}"),
        "participant_log": [people_out(p) for p in sorted(period_people, key=lambda p: p.joined, reverse=True)[:PARTICIPANT_LOG_LIMIT]],
        "participant_total": len(period_people),
        "period_totals": {
            "sessions": len([r for r in period_rows if r.status != "Cancelled"]),
            "completed": len([r for r in period_rows if r.status == "Completed"]),
            "not_held": len([r for r in period_rows if r.status == "Not held"]),
            "people": len({p.person for p in period_people}),
            "hours": round(sum(delivered_h.values()), 1),
        },
    }


def _timeline(accounts, zoom_account, event_type, host, hosts):
    """Today's per-account timeline (the former Live Board), with the page filters applied."""
    board = get_live_board()
    host_label = hosts.get(host, host) if host else None
    rows = []
    for a in board.get("accounts", []):
        if zoom_account and a["name"] != zoom_account:
            continue
        evs = [e for e in a["events"]
               if (not event_type or e["kind"] == event_type) and (not host_label or e["host"] == host_label)]
        live = [e for e in evs if e["state"] == "Live"]
        upcoming = [e for e in evs if e["state"] == "Upcoming"]
        extra = accounts.get(a["name"]) or frappe._dict()
        rows.append({**a, "events": evs, "live": live, "next": upcoming[0] if upcoming else None,
                     "count": len(evs), "done": len([e for e in evs if e["state"] == "Ended"]),
                     "next7": extra.get("next7", 0), "problems": extra.get("problems", 0)})
    return {
        "now_min": board.get("now_min"),
        "accounts": rows,
        "busy": len([a for a in rows if a["live"]]),
        "remaining": sum(1 for a in rows for e in a["events"] if e["state"] in ("Upcoming", "Due now")),
    }


def _chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]
