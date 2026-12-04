"""Scheduled reconciliation with Zoom (safety net for missed webhooks) and backfills."""
import frappe
from frappe.utils import add_days, cint, now_datetime

from zoomops.exceptions import ZoomAPIError, ZoomError
from zoomops.meetings import MEETING, WEBINAR, mark_deleted_remotely, upsert_from_remote, upsert_host
from zoomops.utils import from_zoom_time, normalize_zoom_time, to_zoom_time
from zoomops.zoom_client import ZoomClient, encode_uuid


def sync_hosts(client, account):
    hosts = []
    for user in client.paginate("/users", "users", {"status": "active"}):
        name = upsert_host(account, user)
        if name:
            hosts.append(name)
    licensed = frappe.db.count("Zoom Host", {"zoom_account": account, "user_type": "Licensed"})
    frappe.db.set_value("Zoom Account", account, "licensed_hosts", licensed, update_modified=False)
    return hosts


def _differs(local, remote):
    if (local.topic or "") != (remote.get("topic") or ""):
        return True
    if cint(local.duration) != cint(remote.get("duration")):
        return True
    if remote.get("start_time") and to_zoom_time(local.start_time) != normalize_zoom_time(remote.get("start_time")):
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
        frappe.db.set_value("Zoom Host", host, "webinar_licence", 1, update_modified=False)

    for item in remote_list:
        zoom_id = str(item.get("id"))
        seen.add(zoom_id)
        local = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id, "event_type": kind.label},
                                    ["name", "topic", "duration", "start_time"], as_dict=True)
        if local and not _differs(local, item):
            continue
        try:
            full = client.get(f"/{kind.api}/{zoom_id}")
        except ZoomAPIError as e:
            if e.status == 404:
                continue
            raise
        upsert_from_remote(account, full, origin="Scheduler", client=client, kind=kind)
        updated += 1

    missing = frappe.get_all(
        kind.doctype,
        filters={
            "event_type": kind.label,
            "zoom_account": account,
            "host": host,
            "sync_status": "Synced",
            kind.type_field: ["in", [kind.type_rev[c] for c in kind.scheduled_types]],
            "start_time": [">", now_datetime()],
            kind.id_field: ["is", "set"],
        },
        fields=["name", kind.id_field],
    )
    for m in missing:
        zoom_id = m.get(kind.id_field)
        if zoom_id in seen:
            continue
        try:
            client.get(f"/{kind.api}/{zoom_id}")
        except ZoomAPIError as e:
            if e.status == 404:
                mark_deleted_remotely(zoom_id, origin="Scheduler", kind=kind.key)
    return updated


def sync_account(account):
    from zoomops.webinars import sync_upcoming_registrants

    acc = frappe.get_doc("Zoom Account", account)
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
        summary = f"{len(hosts)} hosts, {meetings} meetings and {webinars} webinars imported or updated"
        if problems:
            unique = list(dict.fromkeys(p.split(": ", 1)[-1] for p in problems))
            status = f"Partial: {summary}. Zoom errors: " + " | ".join(unique[:3])
        else:
            status = f"OK: {summary}"
        frappe.db.set_value(
            "Zoom Account",
            account,
            {"last_sync": now_datetime(), "last_sync_status": status[:1000], "last_error": (" | ".join(problems[:3]))[:1000]},
            update_modified=False,
        )
        frappe.db.commit()
    except ZoomError as e:
        frappe.db.rollback()
        frappe.db.set_value(
            "Zoom Account",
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
            if not uuid or frappe.db.exists("Zoom Meeting Instance", {"zoom_uuid": uuid}):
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
            frappe.get_doc(
                {
                    "doctype": "Zoom Meeting Instance",
                    "event_type": kind.label,
                    "zoom_uuid": uuid,
                    kind.link_field: r.name,
                    "zoom_meeting_id": zoom_id,
                    "zoom_account": account,
                    "host": r.host,
                    "topic": details.get("topic") or r.topic,
                    "actual_start": start,
                    "actual_end": end,
                    "status": "Ended" if end else "Live",
                    "duration_min": cint(details.get("duration")),
                }
            ).insert(ignore_permissions=True)
        frappe.db.commit()


def backfill_past_instances(account, days=None):
    """Create meeting/webinar instances that webhooks missed, for the last N days."""
    days = cint(days or frappe.db.get_single_value("ZoomOps Settings", "backfill_days") or 2)
    client = ZoomClient(account, actor="Administrator", origin="Scheduler")
    _backfill_kind(client, account, MEETING, days)
    _backfill_kind(client, account, WEBINAR, days)
