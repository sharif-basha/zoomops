"""Attendance metrics, finalization from Zoom reports, and daily rollups."""
from collections import defaultdict
from datetime import datetime, time, timedelta

import frappe
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from zoomops.exceptions import ZoomError
from zoomops.utils import from_zoom_time, internal_domains, is_internal_email, participant_identity, sha256, user_for_email
from zoomops.zoom_client import ZoomClient, encode_uuid

LATE_JOIN_MINUTES = 5
SESSION_FIELDS = ["name", "display_name", "user_email", "registrant_id", "participant_user_id",
                  "join_time", "leave_time", "internal_user"]


def _intervals(instance, sessions):
    end_default = get_datetime(instance.actual_end) if instance.actual_end else now_datetime()
    by_identity = defaultdict(list)
    for s in sessions:
        if not s.join_time:
            continue
        join = get_datetime(s.join_time)
        leave = get_datetime(s.leave_time) if s.leave_time else end_default
        if leave < join:
            leave = join
        by_identity[participant_identity(s)].append((join, leave, s))
    return by_identity


def _merged_seconds(intervals):
    total, cur_start, cur_end = 0, None, None
    for start, end, _ in sorted(intervals, key=lambda x: x[0]):
        if cur_end is None or start > cur_end:
            if cur_end is not None:
                total += (cur_end - cur_start).total_seconds()
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    if cur_end is not None:
        total += (cur_end - cur_start).total_seconds()
    return total


def compute_instance_metrics(instance_name):
    inst = frappe.get_doc("Meeting Instance", instance_name)
    sessions = frappe.get_all("Meeting Participant Session", filters={"meeting_instance": instance_name}, fields=SESSION_FIELDS)
    if not sessions:
        # no participant detail (e.g. free plan or history import): keep counts Zoom reported, refresh duration only
        if inst.actual_start and inst.actual_end:
            minutes = max((get_datetime(inst.actual_end) - get_datetime(inst.actual_start)).total_seconds() / 60, 0)
            frappe.db.set_value("Meeting Instance", instance_name, "duration_min", round(minutes, 1))
        return
    by_identity = _intervals(inst, sessions)

    events = []
    for intervals in by_identity.values():
        for start, end, _ in intervals:
            events.append((start, 1))
            events.append((end, -1))
    peak = current = 0
    for _, delta in sorted(events, key=lambda e: (e[0], e[1])):
        current += delta
        peak = max(peak, current)

    total_seconds = sum(_merged_seconds(iv) for iv in by_identity.values())
    unique = len(by_identity)
    duration_min = 0.0
    if inst.actual_start and inst.actual_end:
        duration_min = max((get_datetime(inst.actual_end) - get_datetime(inst.actual_start)).total_seconds() / 60, 0)
    avg_minutes = (total_seconds / 60 / unique) if unique else 0
    avg_percent = min(avg_minutes / duration_min * 100, 100) if duration_min else 0

    late = 0
    if inst.actual_start:
        threshold = get_datetime(inst.actual_start) + timedelta(minutes=LATE_JOIN_MINUTES)
        late = sum(1 for iv in by_identity.values() if min(i[0] for i in iv) > threshold)

    start_delay = 0
    if inst.zoom_meeting and inst.actual_start:
        scheduled = frappe.db.get_value("Online Meeting", inst.zoom_meeting, ["start_time", "meeting_type"], as_dict=True)
        if scheduled and scheduled.start_time and scheduled.meeting_type == "Scheduled":
            start_delay = (get_datetime(inst.actual_start) - get_datetime(scheduled.start_time)).total_seconds() / 60

    frappe.db.set_value(
        "Meeting Instance",
        instance_name,
        {
            "participant_count": len(sessions),
            "unique_participants": unique,
            "peak_concurrency": peak,
            "late_joiners": late,
            "total_participant_minutes": round(total_seconds / 60, 1),
            "avg_attendance_minutes": round(avg_minutes, 1),
            "avg_attendance_percent": round(avg_percent, 1),
            "duration_min": round(duration_min, 1),
            "start_delay_minutes": round(start_delay, 1),
        },
    )


def _fetch_report_participants(client, uuid, event_type="Meeting"):
    encoded = encode_uuid(uuid)
    kind = "webinars" if event_type == "Webinar" else "meetings"
    past = "past_webinars" if event_type == "Webinar" else "past_meetings"
    for path, key in ((f"/report/{kind}/{encoded}/participants", "participants"),
                      (f"/{past}/{encoded}/participants", "participants")):
        try:
            return list(client.paginate(path, key))
        except ZoomError:
            continue
    return None


def finalize_instance(instance_name):
    """Replace webhook-built sessions with Zoom's authoritative participant report."""
    from zoomops.google_meet import is_google

    if is_google(frappe.db.get_value("Meeting Instance", instance_name, "zoom_account")):
        from zoomops.google_meet import finalize_instance as google_finalize

        return google_finalize(instance_name)
    inst = frappe.get_doc("Meeting Instance", instance_name)
    if inst.status == "Finalized":
        return
    attempts = cint(inst.finalize_attempts) + 1
    client = ZoomClient(inst.zoom_account, actor="Administrator", origin="Scheduler")

    if not inst.actual_end:
        try:
            past = "past_webinars" if inst.event_type == "Webinar" else "past_meetings"
            details = client.get(f"/{past}/{encode_uuid(inst.zoom_uuid)}")
            if details.get("end_time"):
                frappe.db.set_value("Meeting Instance", instance_name, "actual_end", from_zoom_time(details["end_time"]))
        except ZoomError:
            pass

    rows = _fetch_report_participants(client, inst.zoom_uuid, inst.event_type)
    if rows:
        domains = internal_domains()
        frappe.db.delete("Meeting Participant Session", {"meeting_instance": instance_name})
        for r in rows:
            join = from_zoom_time(r.get("join_time"))
            leave = from_zoom_time(r.get("leave_time"))
            pkey = r.get("participant_user_id") or r.get("user_id") or r.get("id") or r.get("name") or ""
            email = r.get("user_email") or r.get("email")
            frappe.get_doc(
                {
                    "doctype": "Meeting Participant Session",
                    "meeting_instance": instance_name,
                    "zoom_meeting": inst.zoom_meeting,
                    "zoom_account": inst.zoom_account,
                    "display_name": r.get("name"),
                    "user_email": email,
                    "join_time": join,
                    "leave_time": leave,
                    "duration_sec": cint(r.get("duration")),
                    "participant_user_id": r.get("id"),
                    "participant_uuid": r.get("participant_user_id") or r.get("user_id"),
                    "registrant_id": r.get("registrant_id"),
                    "internal_user": 1 if (r.get("id") or is_internal_email(email, domains)) else 0,
                    "frappe_user": user_for_email(email),
                    "source": "Report",
                    "session_key": sha256(f"{instance_name}|report|{pkey}|{join}|{leave}")[:40],
                }
            ).insert(ignore_permissions=True)

    done = bool(rows) or attempts >= 3
    frappe.db.set_value(
        "Meeting Instance",
        instance_name,
        {"finalize_attempts": attempts, "status": "Finalized" if done else "Ended"},
    )
    compute_instance_metrics(instance_name)
    if inst.event_type == "Webinar" and inst.zoom_meeting:
        if done:
            try:
                from zoomops.webinars import sync_registrants

                sync_registrants(inst.zoom_meeting, client)
            except ZoomError:
                pass
        update_registrant_attendance(inst.zoom_meeting)
    frappe.db.commit()


def update_registrant_attendance(webinar):
    """Mark which registrants attended (matched by email) across all runs of a webinar."""
    instances = frappe.get_all("Meeting Instance", filters={"zoom_meeting": webinar},
                               fields=["name", "actual_start", "actual_end"])
    minutes_by_email = defaultdict(float)
    for inst in instances:
        sessions = frappe.get_all("Meeting Participant Session", filters={"meeting_instance": inst.name}, fields=SESSION_FIELDS)
        for intervals in _intervals(inst, sessions).values():
            email = (intervals[0][2].user_email or "").strip().lower()
            if email:
                minutes_by_email[email] += _merged_seconds(intervals) / 60
    registrants = frappe.get_all("Webinar Registrant", filters={"zoom_webinar": webinar}, fields=["name", "email", "status"])
    attended = 0
    for r in registrants:
        minutes = minutes_by_email.get((r.email or "").strip().lower(), 0)
        frappe.db.set_value("Webinar Registrant", r.name,
                            {"attended": 1 if minutes else 0, "attended_minutes": round(minutes, 1)})
        attended += 1 if minutes else 0
    approved = len([r for r in registrants if r.status == "Approved"])
    for inst in instances:
        frappe.db.set_value("Meeting Instance", inst.name,
                            {"registrants_approved": approved, "registrants_attended": attended})


def rollup_day(day):
    day = getdate(day)
    start = datetime.combine(day, time.min)
    end = start + timedelta(days=1)
    for account in frappe.get_all("Meeting Account", pluck="name"):
        instances = frappe.get_all(
            "Meeting Instance",
            filters=[["zoom_account", "=", account], ["actual_start", ">=", start], ["actual_start", "<", end]],
            fields=["name", "host", "event_type", "duration_min", "unique_participants", "total_participant_minutes", "avg_attendance_percent"],
        )
        name = f"{account}-{day}"
        if not instances and not frappe.db.exists("Meeting Usage Daily", name):
            continue
        identities = set()
        if instances:
            sessions = frappe.get_all(
                "Meeting Participant Session",
                filters={"meeting_instance": ["in", [i.name for i in instances]]},
                fields=SESSION_FIELDS,
            )
            identities = {participant_identity(s) for s in sessions}
        count = len(instances)
        minutes = sum(flt(i.duration_min) for i in instances)
        values = {
            "meetings_held": count,
            "webinars_held": len([i for i in instances if i.event_type == "Webinar"]),
            "meeting_minutes": round(minutes, 1),
            "participants": sum(cint(i.unique_participants) for i in instances),
            "unique_participants": len(identities),
            "participant_minutes": round(sum(flt(i.total_participant_minutes) for i in instances), 1),
            "avg_duration_min": round(minutes / count, 1) if count else 0,
            "active_hosts": len({i.host for i in instances if i.host}),
            "avg_attendance_percent": round(sum(flt(i.avg_attendance_percent) for i in instances) / count, 1) if count else 0,
        }
        if frappe.db.exists("Meeting Usage Daily", name):
            frappe.db.set_value("Meeting Usage Daily", name, values)
        else:
            frappe.get_doc({"doctype": "Meeting Usage Daily", "date": day, "zoom_account": account, **values}).insert(ignore_permissions=True)
    frappe.db.commit()


def meeting_insights(instance_name):
    inst = frappe.get_doc("Meeting Instance", instance_name)
    sessions = frappe.get_all("Meeting Participant Session", filters={"meeting_instance": instance_name}, fields=SESSION_FIELDS)
    by_identity = _intervals(inst, sessions)
    duration_min = flt(inst.duration_min)

    attendees = []
    for intervals in by_identity.values():
        first = intervals[0][2]
        minutes = _merged_seconds(intervals) / 60
        attendees.append(
            {
                "name": first.display_name or first.user_email or "Unknown",
                "email": first.user_email or "",
                "internal": cint(first.internal_user),
                "first_join": str(min(i[0] for i in intervals)),
                "last_leave": str(max(i[1] for i in intervals)),
                "minutes": round(minutes, 1),
                "percent": round(min(minutes / duration_min * 100, 100), 1) if duration_min else 0,
                "sessions": len(intervals),
            }
        )
    attendees.sort(key=lambda a: -a["minutes"])

    labels, values = [], []
    if inst.actual_start:
        start = get_datetime(inst.actual_start)
        end = get_datetime(inst.actual_end) if inst.actual_end else now_datetime()
        total = max(int((end - start).total_seconds() // 60), 1)
        step = max(total // 120, 1)
        flat = [iv for ivs in by_identity.values() for iv in ivs]
        for minute in range(0, total + 1, step):
            t = start + timedelta(minutes=minute)
            labels.append(t.strftime("%H:%M"))
            values.append(sum(1 for s, e, _ in flat if s <= t < e))
    return {
        "summary": {
            "duration_min": duration_min,
            "unique_participants": cint(inst.unique_participants),
            "peak_concurrency": cint(inst.peak_concurrency),
            "avg_attendance_percent": flt(inst.avg_attendance_percent),
            "late_joiners": cint(inst.late_joiners),
        },
        "timeline": {"labels": labels, "values": values},
        "attendees": attendees,
    }
