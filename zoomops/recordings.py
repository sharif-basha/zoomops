"""Pull cloud recordings from Zoom (works without webhooks).

Zoom lists recordings per user for a date range of at most one month, so longer
imports walk back in 30-day windows. Each recording file becomes one Meeting Recording,
linked to its Online Meeting and to the run (Meeting Instance) it was made in.
Existing files are updated, so a file still "processing" in Zoom becomes "completed".
"""
from datetime import timedelta

import frappe
from frappe.utils import add_to_date, cint, getdate, now_datetime

from zoomops.archive import initial_status
from zoomops.exceptions import ZoomAPIError, ZoomError
from zoomops.meetings import MEETING, WEBINAR
from zoomops.utils import from_zoom_time
from zoomops.zoom_client import ZoomClient

SCOPE_HINT = "cloud_recording:read:list_user_recordings:admin"
MAX_DAYS = 365


def _kind_for(item):
    zoom_id = str(item.get("id") or "")
    if zoom_id:
        etype = frappe.db.get_value("Online Meeting", {"zoom_meeting_id": zoom_id}, "event_type")
        if etype:
            return WEBINAR if etype == "Webinar" else MEETING
    return WEBINAR if cint(item.get("type")) in (5, 6, 9) else MEETING


def _instance_for(account, host, item, kind):
    """The run this recording belongs to; created (as Ended) when ZoomOps has not seen the run yet."""
    uuid = item.get("uuid")
    if not uuid:
        return None, None
    row = frappe.db.get_value("Meeting Instance", {"zoom_uuid": uuid}, ["name", "zoom_meeting"], as_dict=True)
    if row:
        return row.name, row.zoom_meeting
    zoom_id = str(item.get("id") or "")
    parent = frappe.db.get_value("Online Meeting", {"zoom_meeting_id": zoom_id, "event_type": kind.label}) if zoom_id else None
    start = from_zoom_time(item.get("start_time"))
    duration = cint(item.get("duration"))
    from zoomops.sync import insert_instance

    name = insert_instance({
        "event_type": kind.label,
        "zoom_uuid": uuid,
        "zoom_meeting_id": zoom_id,
        "zoom_meeting": parent,
        "zoom_account": account,
        "host": host if frappe.db.exists("Meeting Host", host) else None,
        "topic": item.get("topic"),
        "actual_start": start or now_datetime(),
        "actual_end": add_to_date(start, minutes=duration) if start and duration else None,
        "duration_min": duration or None,
        "status": "Ended",  # the finalize job then fetches the attendee report
    })
    return name, parent


def store_recording_item(account, host, item):
    """Create or update the Meeting Recording rows for one meeting item from Zoom. Returns (added, updated)."""
    kind = _kind_for(item)
    instance, meeting = _instance_for(account, host, item, kind)
    added = updated = 0
    for f in item.get("recording_files") or []:
        file_id = f.get("id")
        if not file_id:
            continue
        values = {
            "meeting_instance": instance,
            "zoom_meeting": meeting,
            "zoom_account": account,
            "host": host if frappe.db.exists("Meeting Host", host) else None,
            "event_type": kind.label,
            "topic": item.get("topic"),
            "recording_type": f.get("recording_type") or f.get("file_type"),
            "file_type": f.get("file_type"),
            "file_extension": f.get("file_extension"),
            "file_size_mb": round((f.get("file_size") or 0) / 1048576, 1),
            "recording_start": from_zoom_time(f.get("recording_start")),
            "recording_end": from_zoom_time(f.get("recording_end")),
            "play_url": f.get("play_url"),
            "share_url": item.get("share_url"),
            "passcode": item.get("recording_play_passcode") or item.get("password"),
            "status": f.get("status"),
            "download_url": f.get("download_url"),
            "file_size_bytes": f.get("file_size") or None,
        }
        name = frappe.db.get_value("Meeting Recording", {"recording_file_id": file_id})
        if name:
            current = frappe.db.get_value("Meeting Recording", name, list(values) + ["archive_status"], as_dict=True)
            changes = {k: v for k, v in values.items()
                       if v not in (None, "") and ("" if current.get(k) is None else str(current.get(k))) != str(v)}
            if not current.get("archive_status"):
                status = initial_status(values["file_type"], values["download_url"])
                if status:
                    changes["archive_status"] = status
            if changes:
                frappe.db.set_value("Meeting Recording", name, changes, update_modified=True)
                updated += 1
        else:
            frappe.get_doc({"doctype": "Meeting Recording", "recording_file_id": file_id,
                            "archive_status": initial_status(values["file_type"], values["download_url"]), **values}).insert(ignore_permissions=True)
            added += 1
    return added, updated


def pull_recordings(client, account, hosts, days=2, problems=None):
    """Fetch every host's cloud recordings for the last `days` days. Returns (added, updated)."""
    days = min(max(cint(days) or 2, 1), MAX_DAYS)
    today = getdate(now_datetime())
    added = updated = 0
    for host in hosts:
        end = today
        oldest = today - timedelta(days=days - 1)
        while end >= oldest:
            start = max(oldest, end - timedelta(days=29))
            params = {"from": str(start), "to": str(end), "trash": "false"}
            try:
                for item in client.paginate(f"/users/{host}/recordings", "meetings", params):
                    a, u = store_recording_item(account, host, item)
                    added += a
                    updated += u
            except ZoomAPIError as e:
                message = str(e)
                if problems is not None:
                    problems.append(f"Recordings for {host}: {message}")
                if "scope" in message.lower() or getattr(e, "status", None) in (401, 403):
                    return added, updated  # same answer for every host; stop asking
                break
            end = start - timedelta(days=1)
        frappe.db.commit()
    return added, updated


def import_recordings(account, days=90):
    """Background job behind Meeting Account → Import Recordings."""
    from zoomops.google_meet import is_google
    from zoomops.sync import sync_hosts

    if is_google(account):
        from zoomops.google_meet import import_history as google_history

        return google_history(account, min(cint(days) or 90, 180))  # same 180-day limit as Import Past Meetings

    days = min(max(cint(days) or 90, 1), MAX_DAYS)
    client = ZoomClient(account, actor="Administrator", origin="Scheduler")
    problems = []
    try:
        hosts = sync_hosts(client, account)
        added, updated = pull_recordings(client, account, hosts, days, problems)
        status = f"Recordings ({days} days): {added} files added, {updated} updated"
        if problems:
            unique = list(dict.fromkeys(p.split(": ", 1)[-1] for p in problems))
            status += ". Zoom errors: " + " | ".join(unique[:2])
            if any("scope" in p.lower() for p in unique):
                status += f" (add the scope {SCOPE_HINT} to the Zoom app)"
    except ZoomError as e:
        frappe.db.rollback()
        status = f"Recordings import failed: {e}"
    frappe.db.set_value("Meeting Account", account, {"last_sync": now_datetime(), "last_sync_status": status[:1000]},
                        update_modified=False)
    frappe.db.commit()
