"""Scheduled reconciliation with Zoom (safety net for missed webhooks) and backfills."""
import frappe
from datetime import timedelta

from frappe.utils import add_days, add_to_date, cint, now_datetime

from zoomops.exceptions import ZoomAPIError, ZoomError
from zoomops.meetings import (MEETING, WEBINAR, mark_deleted_remotely, remote_canonical, resolve_missing,
                              upsert_from_remote, upsert_host)
from zoomops.utils import from_zoom_time, json_loads, normalize_zoom_time, to_zoom_time
from zoomops.zoom_client import ZoomClient, encode_uuid


def sync_hosts(client, account):
    hosts = []
    for user in client.paginate("/users", "users", {"status": "active"}):
        name = upsert_host(account, user)
        if name:
            hosts.append(name)
    licensed = frappe.db.count("Meeting Host", {"zoom_account": account, "user_type": "Licensed"})
    frappe.db.set_value("Meeting Account", account, "licensed_hosts", licensed, update_modified=False)
    return hosts


FULL_REFRESH_HOURS = 24


def _differs(local, remote):
    """Does Zoom's list entry differ from Desk, or has the record not been fully re-read for a day?

    The list only carries topic, time, duration, time zone and agenda; settings, passcode and
    recurrence changes made in Zoom are picked up by the daily full re-read."""
    if (local.topic or "").strip() != (remote.get("topic") or "").strip():
        return True
    if cint(local.duration) != cint(remote.get("duration")):
        return True
    if remote.get("start_time") and to_zoom_time(local.start_time) != normalize_zoom_time(remote.get("start_time")):
        return True
    if "agenda" in remote and (local.agenda or "").strip() != (remote.get("agenda") or "").strip():
        return True
    if remote.get("timezone") and local.timezone and local.timezone != remote.get("timezone"):
        return True
    if not local.last_synced_at or local.last_synced_at < add_to_date(now_datetime(), hours=-FULL_REFRESH_HOURS):
        return True
    return False


def _sync_host_events(client, account, host, kind, params, problems):
    """Import new/changed events of one kind for one host; detect deletions. Returns count updated."""
    updated, seen = 0, set()
    try:
        remote_list = list(client.paginate(f"/users/{host}/{kind.api}", kind.api, params))
    except ZoomAPIError as e:
        message = str(e)
        no_webinar_plan = kind is WEBINAR and "scope" not in message.lower()
        if not no_webinar_plan:  # a missing webinar licence is normal; anything else is reported
            problems.append(f"{kind.label}s for {host}: {message}")
        return 0
    if kind is WEBINAR and remote_list:
        frappe.db.set_value("Meeting Host", host, "webinar_licence", 1, update_modified=False)

    for item in remote_list:
        zoom_id = str(item.get("id"))
        seen.add(zoom_id)
        local = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id, "event_type": kind.label},
                                    ["name", "topic", "duration", "start_time", "agenda", "timezone", "last_synced_at"],
                                    as_dict=True)
        if local and not _differs(local, item):
            continue
        try:
            full = client.get(f"/{kind.api}/{zoom_id}")
        except ZoomAPIError as e:
            if e.not_found:
                continue
            raise
        upsert_from_remote(account, full, origin="Scheduler", client=client, kind=kind)
        updated += 1

    updated += detect_deleted(client, account, host, kind, seen)
    return updated


def detect_deleted(client, account, host, kind, seen):
    """Mark sessions that Zoom no longer has as 'Deleted Remotely'.

    Checks every synced session of this host that Zoom did not list, unless it ended
    more than a day ago and is not recurring (Zoom drops those from its lists anyway).
    """
    recent = add_days(now_datetime(), -1)
    rows = frappe.get_all(
        kind.doctype,
        filters={
            "event_type": kind.label,
            "zoom_account": account,
            "host": host,
            "sync_status": "Synced",
            kind.id_field: ["is", "set"],
        },
        fields=["name", kind.id_field, kind.type_field, "end_time", "start_time"],
        limit_page_length=1000,
    )
    marked = 0
    for m in rows:
        zoom_id = m.get(kind.id_field)
        if zoom_id in seen:
            continue
        recurring = (m.get(kind.type_field) or "").startswith("Recurring")
        if not recurring and m.end_time and m.end_time < recent:
            continue
        try:
            client.get(f"/{kind.api}/{zoom_id}")
        except ZoomAPIError as e:
            if e.not_found and resolve_missing(client, account, zoom_id, kind, origin="Scheduler") == "deleted":
                marked += 1
    return marked


def sync_account(account):
    from zoomops.google_meet import is_google
    from zoomops.webinars import sync_upcoming_registrants

    if is_google(account):
        from zoomops.google_meet import sync_account as google_sync

        return google_sync(account)

    acc = frappe.get_doc("Meeting Account", account)
    if not acc.enabled:
        return
    client = ZoomClient(account, actor="Administrator", origin="Scheduler")
    meetings = webinars = 0
    problems = []
    try:
        hosts = sync_hosts(client, account)
        for host in hosts:
            meetings += _sync_host_events(client, account, host, MEETING, {"type": "upcoming"}, problems)
            webinars += _sync_host_events(client, account, host, WEBINAR, {}, problems)
            frappe.db.commit()
        sync_upcoming_registrants(account, client)
        live = refresh_now_window(client, account)
        _backfill_kind(client, account, MEETING, 1)   # today's finished runs, without waiting for the nightly job
        _backfill_kind(client, account, WEBINAR, 1)
        recordings = _pull_recent_recordings(client, account, hosts, problems)
        summary = f"{len(hosts)} hosts, {meetings} meetings and {webinars} webinars imported or updated, {live} running now"
        if recordings:
            summary += f", {recordings} recording files added or updated"
        if problems:
            unique = list(dict.fromkeys(p.split(": ", 1)[-1] for p in problems))
            status = f"Partial: {summary}. Zoom errors: " + " | ".join(unique[:3])
        else:
            status = f"OK: {summary}"
        frappe.db.set_value(
            "Meeting Account",
            account,
            {"last_sync": now_datetime(), "last_sync_status": status[:1000], "last_error": (" | ".join(problems[:3]))[:1000]},
            update_modified=False,
        )
        frappe.db.commit()
    except ZoomError as e:
        frappe.db.rollback()
        frappe.db.set_value(
            "Meeting Account",
            account,
            {"last_sync": now_datetime(), "last_sync_status": f"Failed: {e}"[:500], "last_error": str(e)[:500]},
            update_modified=False,
        )
        frappe.db.commit()


def _backfill_kind(client, account, kind, days):
    rows = frappe.get_all(
        kind.doctype,
        filters={
            "event_type": kind.label,
            "zoom_account": account,
            kind.id_field: ["is", "set"],
            "start_time": ["between", [add_days(now_datetime(), -days), now_datetime()]],
        },
        fields=["name", kind.id_field, "topic", "host"],
    )
    past = "past_meetings" if kind is MEETING else "past_webinars"
    for r in rows:
        zoom_id = r.get(kind.id_field)
        try:
            data = client.get(f"/{past}/{zoom_id}/instances")
        except ZoomError:
            continue
        for inst in data.get("meetings") or data.get("webinars") or []:
            uuid = inst.get("uuid")
            if not uuid or frappe.db.exists("Meeting Instance", {"zoom_uuid": uuid}):
                continue
            details = {}
            for path in ((f"/past_meetings/{encode_uuid(uuid)}",) if kind is MEETING
                         else (f"/report/webinars/{encode_uuid(uuid)}", f"/past_webinars/{encode_uuid(uuid)}")):
                try:
                    details = client.get(path)
                    break
                except ZoomError:
                    continue
            start = from_zoom_time(details.get("start_time") or inst.get("start_time"))
            end = from_zoom_time(details.get("end_time"))
            if not end and start and cint(details.get("duration")):
                end = add_to_date(start, minutes=cint(details.get("duration")))
            insert_instance(
                {
                    "doctype": "Meeting Instance",
                    "event_type": kind.label,
                    "zoom_uuid": uuid,
                    kind.link_field: r.name,
                    "zoom_meeting_id": zoom_id,
                    "zoom_account": account,
                    "host": r.host,
                    "topic": details.get("topic") or r.topic,
                    "actual_start": start,
                    "actual_end": end,
                    # Zoom lists only finished runs as past; Ended lets the finalize job fetch attendance
                    "status": "Ended",
                    "duration_min": cint(details.get("duration")),
                }
            )
        frappe.db.commit()


def insert_instance(values):
    """Insert a Meeting Instance unless another job created the same run first (unique zoom_uuid)."""
    existing = frappe.db.get_value("Meeting Instance", {"zoom_uuid": values.get("zoom_uuid")})
    if existing:
        return existing
    try:
        doc = frappe.get_doc({"doctype": "Meeting Instance", **values})
        doc.insert(ignore_permissions=True)
        return doc.name
    except (frappe.DuplicateEntryError, frappe.UniqueValidationError):
        return frappe.db.get_value("Meeting Instance", {"zoom_uuid": values.get("zoom_uuid")})


def backfill_past_instances(account, days=None):
    """Create meeting/webinar instances that webhooks missed, for the last N days."""
    days = cint(days or frappe.db.get_single_value("ZoomOps Settings", "backfill_days") or 2)
    from zoomops.google_meet import is_google

    if is_google(account):
        from zoomops.google_meet import import_history as google_history

        return google_history(account, days)
    client = ZoomClient(account, actor="Administrator", origin="Scheduler")
    _backfill_kind(client, account, MEETING, days)
    _backfill_kind(client, account, WEBINAR, days)


# ---------------------------------------------------------------------------
# History import: past meetings that only exist in Zoom
# ---------------------------------------------------------------------------
REPORT_TYPES = {1: "Instant", 2: "Scheduled", 3: "Recurring (No Fixed Time)", 4: "Instant", 8: "Recurring (Fixed Time)"}


def _windows(days, size=30):
    """(from, to) date strings in <=30-day windows, oldest first (Zoom's report limit is one month per call)."""
    end = now_datetime().date()
    start = end - timedelta(days=days)
    out = []
    cur = start
    while cur <= end:
        nxt = min(cur + timedelta(days=size - 1), end)
        out.append((str(cur), str(nxt)))
        cur = nxt + timedelta(days=1)
    return out


def _ensure_parent(client, account, row, host):
    """Find or create the Online Meeting a past run belongs to. Returns its name."""
    zoom_id = str(row.get("id") or "")
    if not zoom_id:
        return None
    name = frappe.db.get_value("Online Meeting", {"zoom_meeting_id": zoom_id, "event_type": "Meeting"})
    if name:
        return name
    try:  # still exists in Zoom (recurring, or not yet expired): import the full meeting
        full = client.get(f"/meetings/{zoom_id}")
        return upsert_from_remote(account, full, origin="Scheduler", client=client, kind=MEETING)
    except ZoomAPIError as e:
        if not (e.not_found or e.status == 400):
            raise
    start = from_zoom_time(row.get("start_time"))
    doc = frappe.new_doc("Online Meeting")
    doc.update(
        {
            "event_type": "Meeting",
            "zoom_account": account,
            "host": host,
            "topic": row.get("topic") or f"Zoom meeting {zoom_id}",
            "meeting_type": REPORT_TYPES.get(cint(row.get("type")), "Scheduled"),
            "start_time": start,
            "duration": cint(row.get("duration")) or 1,
            "zoom_meeting_id": zoom_id,
            "zoom_uuid": row.get("uuid"),
            "source": "Zoom",
            "sync_status": "Completed",
            "last_synced_at": now_datetime(),
        }
    )
    doc.flags.zoomops_from_sync = True
    doc.insert(ignore_permissions=True, ignore_mandatory=True)
    return doc.name


def _ensure_run(account, row, parent, host):
    uuid = row.get("uuid")
    if not uuid or frappe.db.exists("Meeting Instance", {"zoom_uuid": uuid}):
        return False
    return bool(insert_instance(
        {
            "event_type": "Meeting",
            "zoom_uuid": uuid,
            "zoom_meeting": parent,
            "zoom_meeting_id": str(row.get("id") or ""),
            "zoom_account": account,
            "host": host,
            "topic": row.get("topic"),
            "actual_start": from_zoom_time(row.get("start_time")),
            "actual_end": from_zoom_time(row.get("end_time")),
            "duration_min": cint(row.get("duration")),
            "unique_participants": cint(row.get("participants_count")),
            "status": "Ended",  # the 5-minute finalize job then pulls the attendee list
        }
    ))


def _history_from_reports(client, account, host, days, counts):
    for date_from, date_to in _windows(days):
        rows = client.paginate(f"/report/users/{host}/meetings", "meetings",
                               {"from": date_from, "to": date_to, "type": "past"})
        for row in rows:
            parent = _ensure_parent(client, account, row, host)
            if parent and _ensure_run(account, row, parent, host):
                counts["runs"] += 1
        frappe.db.commit()


def _history_from_previous_list(client, account, host, counts):
    """Fallback without the report API: scheduled meetings Zoom still lists as previous."""
    for item in client.paginate(f"/users/{host}/meetings", "meetings", {"type": "previous_meetings"}):
        zoom_id = str(item.get("id"))
        if frappe.db.exists("Online Meeting", {"zoom_meeting_id": zoom_id, "event_type": "Meeting"}):
            continue
        try:
            full = client.get(f"/meetings/{zoom_id}")
        except ZoomAPIError:
            continue
        if upsert_from_remote(account, full, origin="Scheduler", client=client, kind=MEETING):
            counts["meetings"] += 1
    frappe.db.commit()


def _pull_recent_recordings(client, account, hosts, problems):
    """Recordings of the last 2 days; a recording problem never fails the rest of the sync."""
    from zoomops.recordings import pull_recordings

    try:
        added, updated = pull_recordings(client, account, hosts, days=2, problems=problems)
        return added + updated
    except ZoomError as e:
        problems.append(f"Recordings: {e}")
        return 0


def import_history(account, days=90):
    """Import past meetings (and their runs) for every host of an account, up to 180 days back."""
    days = min(max(cint(days) or 90, 1), 180)
    from zoomops.google_meet import is_google

    if is_google(account):
        from zoomops.google_meet import import_history as google_history

        return google_history(account, days)
    client = ZoomClient(account, actor="Administrator", origin="Scheduler")
    before = frappe.db.count("Online Meeting", {"zoom_account": account})
    counts = {"runs": 0, "meetings": 0}
    problems = []
    try:
        hosts = sync_hosts(client, account)
        for host in hosts:
            try:
                _history_from_reports(client, account, host, days, counts)
            except ZoomAPIError as e:
                problems.append(str(e))
                try:
                    _history_from_previous_list(client, account, host, counts)
                except ZoomAPIError as e2:
                    problems.append(str(e2))
        # webinars: past webinars are already listed by the regular sync; add their runs
        _backfill_kind(client, account, WEBINAR, days)
        _backfill_kind(client, account, MEETING, days)
        added = frappe.db.count("Online Meeting", {"zoom_account": account}) - before
        status = f"History ({days} days): {added} meetings/webinars added, {counts['runs']} past runs imported"
        if problems:
            unique = list(dict.fromkeys(problems))
            status += ". Zoom errors: " + " | ".join(unique[:2])
        frappe.db.set_value("Meeting Account", account, {"last_sync": now_datetime(), "last_sync_status": status[:1000]},
                            update_modified=False)
        frappe.db.commit()
    except ZoomError as e:
        frappe.db.rollback()
        frappe.db.set_value("Meeting Account", account,
                            {"last_sync": now_datetime(), "last_sync_status": f"History import failed: {e}"[:1000]},
                            update_modified=False)
        frappe.db.commit()


def refresh_now_window(client, account):
    """Ask Zoom which sessions around the current time are running (works without webhooks).

    Updates Online Meeting.zoom_status ('started' while running). Returns how many are running.
    """
    now = now_datetime()
    rows = frappe.get_all(
        "Online Meeting",
        filters={
            "zoom_account": account,
            "sync_status": "Synced",
            "zoom_meeting_id": ["is", "set"],
            "start_time": ["between", [add_to_date(now, hours=-12), add_to_date(now, minutes=30)]],
        },
        fields=["name", "event_type", "zoom_meeting_id", "zoom_status", "base_snapshot"],
        limit_page_length=200,
    )
    running = 0
    for r in rows:
        kind = WEBINAR if r.event_type == "Webinar" else MEETING
        try:
            obj = client.get(f"/{kind.api}/{r.zoom_meeting_id}")
        except ZoomAPIError as e:
            if e.not_found:
                resolve_missing(client, account, r.zoom_meeting_id, kind, origin="Scheduler")
            continue
        if json_loads(r.base_snapshot, {}) != remote_canonical(obj, kind):
            upsert_from_remote(account, obj, origin="Scheduler", client=client, kind=kind)  # changed in Zoom
        status = obj.get("status")
        if status == "started":
            running += 1
        if status and status != r.zoom_status:
            frappe.db.set_value("Online Meeting", r.name, "zoom_status", status, update_modified=False)
    frappe.db.commit()
    return running
