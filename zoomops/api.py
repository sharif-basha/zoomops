"""Whitelisted methods used by the Desk UI (and available to API clients)."""
import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime

from zoomops.audit import write_audit
from zoomops.auth import invalidate_token
from zoomops.exceptions import ZoomError
from zoomops.meetings import DELETED_STATES, LOCKED_STATES, enqueue_push, kind_of
from zoomops.zoom_client import ZoomClient

EVENT_DOCTYPES = ("Online Meeting",)


def _throw_zoom(e):
    frappe.db.commit()  # keep API log / status changes made before the failure
    frappe.throw(getattr(e, "message", None) or str(e), title=_("Meeting platform error"))


def _event_doc(doctype, name, ptype="write"):
    if doctype not in EVENT_DOCTYPES:
        frappe.throw(_("Invalid document type"))
    doc = frappe.get_doc(doctype, name)
    doc.check_permission(ptype)
    return doc


# ---------------------------------------------------------------- accounts
@frappe.whitelist()
def test_connection(account):
    from zoomops.sync import sync_hosts

    frappe.get_doc("Meeting Account", account).check_permission("write")
    from zoomops.google_meet import is_google

    if is_google(account):
        from zoomops.google_meet import test_connection as google_test

        try:
            return google_test(account)
        except ZoomError as e:
            write_audit("Account Connection Failed", "Meeting Account", account, account, after={"error": str(e)})
            frappe.db.set_value("Meeting Account", account, {"auth_status": "Reauthorization Required",
                                                             "last_error": str(e)[:1000]}, update_modified=False)
            _throw_zoom(e)
    invalidate_token(account)
    try:
        client = ZoomClient(account, origin="Desk")
        hosts = sync_hosts(client, account)
    except ZoomError as e:
        write_audit("Account Connection Failed", "Meeting Account", account, account, after={"error": str(e)})
        _throw_zoom(e)
    warnings = []
    licensed_host = frappe.db.get_value("Meeting Host", {"zoom_account": account, "user_type": "Licensed"}, "name") or (hosts[0] if hosts else None)
    if licensed_host:
        try:
            client.get(f"/users/{licensed_host}/meetings", params={"page_size": 1, "type": "upcoming"})
        except ZoomError as e:
            warnings.append(_("Listing meetings failed, so existing meetings cannot be imported: {0}").format(str(e)))
    write_audit("Account Connection Tested", "Meeting Account", account, account, after={"hosts": len(hosts), "warnings": warnings})
    licensed = frappe.db.get_value("Meeting Account", account, "licensed_hosts")
    frappe.db.commit()
    return {"hosts": len(hosts), "licensed_hosts": licensed, "warnings": warnings}


@frappe.whitelist()
def sync_account_now(account):
    frappe.get_doc("Meeting Account", account).check_permission("write")
    frappe.enqueue("zoomops.sync.sync_account", queue="long", timeout=1500, account=account,
                   job_id=f"zoomops-sync-{account}", deduplicate=True)
    write_audit("Manual Sync Requested", "Meeting Account", account, account)
    return True


@frappe.whitelist()
def import_history_now(account, days=90):
    frappe.get_doc("Meeting Account", account).check_permission("write")
    days = min(max(cint(days) or 90, 1), 180)
    frappe.enqueue("zoomops.sync.import_history", queue="long", timeout=7200, account=account, days=days,
                   job_id=f"zoomops-history-{account}", deduplicate=True)
    write_audit("Past Meetings Import Requested", "Meeting Account", account, account, after={"days": days})
    return days


@frappe.whitelist()
def import_recordings_now(account, days=90):
    from zoomops.recordings import MAX_DAYS

    frappe.get_doc("Meeting Account", account).check_permission("write")
    days = min(max(cint(days) or 90, 1), MAX_DAYS)
    frappe.enqueue("zoomops.recordings.import_recordings", queue="long", timeout=7200, account=account, days=days,
                   job_id=f"zoomops-recordings-{account}", deduplicate=True)
    write_audit("Recordings Import Requested", "Meeting Account", account, account, after={"days": days})
    return days


@frappe.whitelist()
def backfill_account_now(account, days=7):
    frappe.get_doc("Meeting Account", account).check_permission("write")
    frappe.enqueue("zoomops.sync.backfill_past_instances", queue="long", timeout=3000, account=account, days=cint(days) or 7)
    return True


# ---------------------------------------------------------------- meetings & webinars
@frappe.whitelist()
def sync_meeting_now(meeting, doctype="Online Meeting"):
    doc = _event_doc(doctype, meeting)
    if doc.sync_status in ("Failed", "Synced"):
        frappe.db.set_value(doctype, meeting, {"sync_status": "Pending", "sync_error": ""}, update_modified=False)
    enqueue_push(meeting, doctype=doctype)
    return True


@frappe.whitelist()
def check_in_zoom(meeting):
    """Look the session up in Zoom now: refresh it, or mark it deleted if Zoom no longer has it."""
    from zoomops.exceptions import ZoomAPIError
    from zoomops.meetings import resolve_missing, upsert_from_remote

    doc = _event_doc("Online Meeting", meeting, "read")
    kind = kind_of(doc)
    if not doc.zoom_meeting_id:
        frappe.throw(_("This has not been created on the meeting platform yet."))
    from zoomops.google_meet import check_now, is_google

    if is_google(doc.zoom_account):
        try:
            return check_now(doc)
        except ZoomError as e:
            _throw_zoom(e)
    client = ZoomClient(doc.zoom_account, origin="Desk")
    try:
        remote = client.get(f"/{kind.api}/{doc.zoom_meeting_id}")
    except ZoomAPIError as e:
        if e.not_found:
            result = resolve_missing(client, doc.zoom_account, doc.zoom_meeting_id, kind, origin="Desk")
            frappe.db.commit()
            return result
        _throw_zoom(e)
    except ZoomError as e:
        _throw_zoom(e)
    if doc.sync_status in ("Pending", "Conflict", "Failed"):
        return "pending"  # a Desk change is waiting or needs attention; Zoom's version is not applied over it
    upsert_from_remote(doc.zoom_account, remote, origin="API", client=client, kind=kind)
    frappe.db.commit()
    return "exists"


@frappe.whitelist()
def cancel_meeting(meeting, doctype="Online Meeting"):
    doc = _event_doc(doctype, meeting)
    if doc.sync_status in DELETED_STATES:
        frappe.throw(_("This is already cancelled."))
    if doc.sync_status in LOCKED_STATES:
        frappe.throw(_("Past sessions cannot be cancelled."))
    frappe.db.set_value(doctype, meeting, {"pending_action": "Delete", "sync_status": "Pending"}, update_modified=False)
    write_audit(f"{kind_of(doc).label} Cancellation Requested", doctype, meeting, doc.zoom_account, origin="Desk")
    enqueue_push(meeting, action="delete", doctype=doctype)
    return True


@frappe.whitelist()
def get_start_url(meeting, doctype="Online Meeting"):
    doc = _event_doc(doctype, meeting)
    kind = kind_of(doc)
    zoom_id = doc.get(kind.id_field)
    if not zoom_id:
        frappe.throw(_("This has not been created on the meeting platform yet."))
    from zoomops.google_meet import is_google

    if is_google(doc.zoom_account):
        write_audit("Host Start Link Opened", doctype, meeting, doc.zoom_account, origin="Desk")
        return doc.join_url  # Google Meet: the host joins with the same link, signed in
    try:
        data = ZoomClient(doc.zoom_account, origin="Desk").get(f"/{kind.api}/{zoom_id}")
    except ZoomError as e:
        _throw_zoom(e)
    write_audit("Host Start Link Opened", doctype, meeting, doc.zoom_account, origin="Desk")
    return data.get("start_url")


@frappe.whitelist()
def get_invitation(meeting):
    doc = _event_doc("Online Meeting", meeting, "read")
    if not doc.zoom_meeting_id:
        frappe.throw(_("This meeting has not been created on the meeting platform yet."))
    from zoomops.google_meet import invitation_text, is_google

    if is_google(doc.zoom_account):
        return invitation_text(doc)
    if doc.event_type == "Webinar":
        return doc.registration_url or doc.join_url
    try:
        data = ZoomClient(doc.zoom_account, origin="Desk").get(f"/meetings/{doc.zoom_meeting_id}/invitation")
    except ZoomError as e:
        _throw_zoom(e)
    return data.get("invitation") or doc.join_url


@frappe.whitelist()
def get_availability(start_time, duration=60, exclude=None, kind="meeting"):
    """Licensed hosts across all accounts and whether they are free in the window."""
    from zoomops.controllers import find_host_clash

    start = get_datetime(start_time)
    end = add_to_date(start, minutes=cint(duration) or 60)
    exclude_doctype = "Online Meeting"
    accounts = frappe.get_list("Meeting Account", filters={"enabled": 1}, pluck="name", order_by="name asc")
    result = []
    for account in accounts:
        filters = {"zoom_account": account, "user_type": "Licensed"}
        if frappe.db.get_value("Meeting Account", account, "platform") == "Google Meet":
            if kind == "webinar":
                continue  # Google Meet has no webinars
            filters["manage_meetings"] = 1  # not every user in the domain
        elif kind == "webinar":
            filters["webinar_licence"] = 1
        hosts = frappe.get_all("Meeting Host", filters=filters, fields=["name", "display_name", "email"])
        for h in hosts:
            clash = find_host_clash(h.name, start, end, exclude_doctype, exclude or "")
            result.append(
                {
                    "account": account,
                    "host": h.name,
                    "host_name": h.display_name or h.email,
                    "busy": bool(clash),
                    "clash": clash.topic if clash else None,
                }
            )
    return result


# ---------------------------------------------------------------- webinars
@frappe.whitelist()
def parse_panelists(text=None, file_url=None):
    """Read a pasted list or an uploaded CSV / Excel file into panelist rows (nothing is saved)."""
    from zoomops.webinars import read_panelist_source

    if not frappe.has_permission("Online Meeting", "write"):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    panelists, errors = read_panelist_source(text, file_url)
    if not panelists and not errors:
        frappe.throw(_("No panelists found. Paste one per line as Name, email or upload a CSV / Excel file."))
    return {"panelists": panelists, "errors": errors[:50], "error_count": len(errors)}


@frappe.whitelist()
def get_panelist_invitations(webinar):
    """All panelists' full invitations as one text block, for copying."""
    from zoomops.webinars import panelist_invitation

    doc = _event_doc("Online Meeting", webinar, "read")
    rows = [r for r in doc.panelists if r.join_url]
    if not rows:
        frappe.throw(_("No panelist links yet. Save the webinar and wait until it is synced with Zoom."))
    sep = "\n\n" + "-" * 40 + "\n\n"
    return sep.join(r.invitation or panelist_invitation(doc, r) for r in rows)


@frappe.whitelist()
def sync_webinar_registrants(webinar):
    from zoomops.webinars import sync_registrants

    doc = _event_doc("Online Meeting", webinar, "read")
    try:
        count = sync_registrants(webinar, ZoomClient(doc.zoom_account, origin="Desk"))
    except ZoomError as e:
        _throw_zoom(e)
    return count


@frappe.whitelist()
def update_registrants(registrants, action):
    from zoomops.webinars import update_registrant_status

    if isinstance(registrants, str):
        registrants = json.loads(registrants)
    try:
        return update_registrant_status(registrants, action)
    except ZoomError as e:
        _throw_zoom(e)


@frappe.whitelist()
def add_registrant(webinar, email, first_name, last_name=None):
    from zoomops.webinars import add_registrant as _add

    try:
        return _add(webinar, email, first_name, last_name)
    except ZoomError as e:
        _throw_zoom(e)


# ---------------------------------------------------------------- conflicts
@frappe.whitelist()
def resolve_conflict(conflict, resolution):
    from zoomops.meetings import resolve_conflict as _resolve

    c = frappe.get_doc("Meeting Sync Conflict", conflict)
    c.check_permission("write")
    frappe.get_doc("Online Meeting", c.zoom_meeting).check_permission("write")
    try:
        return _resolve(conflict, resolution)
    except ZoomError as e:
        _throw_zoom(e)


# ---------------------------------------------------------------- analytics
@frappe.whitelist()
def get_meeting_insights(instance):
    from zoomops.analytics import meeting_insights

    frappe.get_doc("Meeting Instance", instance).check_permission("read")
    return meeting_insights(instance)


@frappe.whitelist()
def refinalize_instance(instance):
    from zoomops.analytics import finalize_instance

    doc = frappe.get_doc("Meeting Instance", instance)
    doc.check_permission("write")
    frappe.db.set_value("Meeting Instance", instance, {"status": "Ended", "finalize_attempts": 0})
    frappe.enqueue(finalize_instance, queue="long", instance_name=instance)
    return True


# ---------------------------------------------------------------- webhook events
@frappe.whitelist()
def retry_webhook_event(event):
    doc = frappe.get_doc("Meeting Webhook Event", event)
    doc.check_permission("write")
    frappe.db.set_value("Meeting Webhook Event", event, "status", "Queued")
    frappe.enqueue("zoomops.webhooks.process_event", queue="short", event=event)
    return True
