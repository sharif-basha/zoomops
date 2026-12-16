"""Data for the Zoom Live Board page: what is running now and today's schedule, per account."""
from datetime import datetime, time, timedelta

import frappe
from frappe.utils import cint, get_datetime, getdate, now_datetime

EVENT_DOCTYPE = "Online Meeting"


def _minutes(dt, day_start):
    return round((get_datetime(dt) - day_start).total_seconds() / 60, 1)


@frappe.whitelist()
def get_live_board(date=None):
    now = now_datetime()
    day = getdate(date) if date else now.date()
    day_start = datetime.combine(day, time.min)
    day_end = day_start + timedelta(days=1)
    is_today = day == now.date()

    accounts = frappe.get_list(
        "Meeting Account",
        filters={"enabled": 1},
        fields=["name", "color", "auth_status", "last_sync", "licensed_hosts"],
        order_by="name asc",
    )
    names = [a.name for a in accounts]
    if not names:
        return {"accounts": [], "totals": {}, "now_min": _minutes(now, day_start), "is_today": is_today, "date": str(day)}

    hosts = {h.name: h.display_name or h.email for h in frappe.get_all(
        "Meeting Host", filters={"zoom_account": ["in", names]}, fields=["name", "display_name", "email"])}

    # Runs that are live right now, or that ran on the chosen day
    instances = frappe.get_list(
        "Meeting Instance",
        filters=[["zoom_account", "in", names], ["actual_start", "<", day_end]],
        or_filters=[["status", "=", "Live"], ["actual_start", ">=", day_start]],
        fields=["name", "topic", "event_type", "zoom_account", "host", "status", "actual_start", "actual_end",
                "zoom_meeting", "unique_participants", "peak_concurrency"],
        limit_page_length=0,
    )
    live_ids = [i.name for i in instances if i.status == "Live"]
    live_counts = {}
    if live_ids:
        for row in frappe.db.sql(
            """select meeting_instance, count(*) as n from `tabMeeting Participant Session`
               where meeting_instance in %s and leave_time is null group by meeting_instance""",
            (tuple(live_ids),), as_dict=True,
        ):
            live_counts[row.meeting_instance] = row.n
    runs_by_parent = {}
    for inst in instances:
        parent = inst.zoom_meeting
        if parent:
            runs_by_parent.setdefault(parent, []).append(inst)

    # Scheduled meetings and webinars for the day (plus ones still running into it)
    events = []
    doctype = EVENT_DOCTYPE
    if True:
        rows = frappe.get_list(
            doctype,
            filters=[
                ["zoom_account", "in", names],
                ["sync_status", "not in", ["Deleted", "Deleted Remotely"]],
                ["start_time", "<", day_end],
                ["end_time", ">", day_start],
            ],
            fields=["name", "event_type", "topic", "zoom_account", "host", "start_time", "end_time", "duration", "join_url",
                    "sync_status", "zoom_status"],
            order_by="start_time asc",
            limit_page_length=0,
        )
        for r in rows:
            runs = runs_by_parent.get(r.name, [])
            live = next((x for x in runs if x.status == "Live"), None)
            done = next((x for x in runs if x.status in ("Ended", "Finalized")), None)
            start, end = get_datetime(r.start_time), get_datetime(r.end_time)
            if live or r.zoom_status == "started":
                state = "Live"
            elif done:
                state = "Ended"
            elif is_today and start <= now < end:
                state = "Due now"  # scheduled to be running, but no start reported by Zoom
            elif end <= now:
                state = "Not started" if is_today or day < now.date() else "Upcoming"
            else:
                state = "Upcoming"
            events.append({
                "doctype": doctype,
                "name": r.name,
                "kind": r.event_type or "Meeting",
                "topic": r.topic,
                "account": r.zoom_account,
                "host": hosts.get(r.host, r.host),
                "start": str(start),
                "end": str(end),
                "start_min": _minutes(start, day_start),
                "end_min": _minutes(end, day_start),
                "state": state,
                "join_url": r.join_url,
                "sync_status": r.sync_status,
                "live_instance": live.name if live else None,
                "live_since_min": _minutes(live.actual_start, day_start) if live else (_minutes(start, day_start) if state == "Live" else None),
                "participants_now": live_counts.get(live.name, 0) if live else None,
                "attended": (done.unique_participants if done else None),
            })

    # Instant / unscheduled meetings that are live but have no scheduled record for the day
    scheduled_names = {e["name"] for e in events}
    for inst in instances:
        if inst.status != "Live" or inst.zoom_meeting in scheduled_names:
            continue
        start = get_datetime(inst.actual_start)
        events.append({
            "doctype": "Meeting Instance",
            "name": inst.name,
            "kind": inst.event_type or "Meeting",
            "topic": inst.topic,
            "account": inst.zoom_account,
            "host": hosts.get(inst.host, inst.host),
            "start": str(start),
            "end": None,
            "start_min": _minutes(start, day_start),
            "end_min": _minutes(now, day_start) if is_today else _minutes(day_end, day_start),
            "state": "Live",
            "join_url": None,
            "sync_status": None,
            "live_instance": inst.name,
            "live_since_min": _minutes(start, day_start),
            "participants_now": live_counts.get(inst.name, 0),
            "attended": None,
        })

    by_account = {a.name: [] for a in accounts}
    for e in events:
        by_account.setdefault(e["account"], []).append(e)

    result = []
    for a in accounts:
        evs = sorted(by_account.get(a.name, []), key=lambda e: e["start_min"])
        live = [e for e in evs if e["state"] == "Live"]
        upcoming = [e for e in evs if e["state"] == "Upcoming"]
        result.append({
            "name": a.name,
            "color": a.color or "#2D8CFF",
            "auth_status": a.auth_status,
            "last_sync": str(a.last_sync) if a.last_sync else None,
            "events": evs,
            "live": live,
            "next": upcoming[0] if upcoming else None,
            "count": len(evs),
            "done": len([e for e in evs if e["state"] == "Ended"]),
        })

    totals = {
        "live": sum(len(a["live"]) for a in result),
        "participants_now": sum(cint(e["participants_now"]) for a in result for e in a["live"]),
        "scheduled": sum(a["count"] for a in result),
        "remaining": sum(1 for a in result for e in a["events"] if e["state"] in ("Upcoming", "Due now")),
        "accounts_busy": sum(1 for a in result if a["live"]),
        "accounts": len(result),
    }
    return {
        "date": str(day),
        "is_today": is_today,
        "now": str(now.replace(microsecond=0)),
        "now_min": _minutes(now, day_start),
        "accounts": result,
        "totals": totals,
    }
