"""Zoom webhook inbox: verify, store, acknowledge; process asynchronously."""
import hashlib
import hmac
import json
import time
import traceback

from werkzeug.wrappers import Response

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, now_datetime

from zoomops.exceptions import ZoomAPIError, ZoomTransientError
from zoomops.meetings import MEETING, WEBINAR, ensure_host, mark_deleted_remotely, resolve_missing, upsert_from_remote
from zoomops.utils import epoch_seconds, from_zoom_time, is_internal_email, sha256, user_for_email
from zoomops.zoom_client import ZoomClient

MAX_SKEW_SECONDS = 300


def _json_response(data, status=200):
    return Response(json.dumps(data), status=status, mimetype="application/json")


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=600, seconds=60)
def receive(account=None):
    raw = frappe.request.get_data() or b""
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return _json_response({"error": "invalid json"}, 400)

    account = account or frappe.request.args.get("account")
    if not account or not frappe.db.exists("Zoom Account", account):
        return _json_response({"error": "unknown account"}, 404)
    secret = frappe.get_doc("Zoom Account", account).get_password("webhook_secret_token", raise_exception=False)
    if not secret:
        return _json_response({"error": "webhook secret not configured"}, 400)

    if body.get("event") == "endpoint.url_validation":
        plain = (body.get("payload") or {}).get("plainToken", "")
        encrypted = hmac.new(secret.encode(), plain.encode(), hashlib.sha256).hexdigest()
        return _json_response({"plainToken": plain, "encryptedToken": encrypted})

    timestamp = frappe.get_request_header("x-zm-request-timestamp") or ""
    signature = frappe.get_request_header("x-zm-signature") or ""
    message = b"v0:" + timestamp.encode() + b":" + raw
    expected = "v0=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return _json_response({"error": "invalid signature"}, 401)
    if abs(time.time() - epoch_seconds(timestamp)) > MAX_SKEW_SECONDS:
        return _json_response({"error": "stale request"}, 401)

    event_id = sha256(raw)
    if frappe.db.exists("Zoom Webhook Event", {"event_id": event_id}):
        return _json_response({"status": "duplicate"})

    event = frappe.get_doc(
        {
            "doctype": "Zoom Webhook Event",
            "event_id": event_id,
            "event_type": body.get("event"),
            "zoom_account": account,
            "status": "Queued",
            "received_at": now_datetime(),
            "attempts": 0,
            "payload": json.dumps(body, indent=1),
        }
    )
    event.insert(ignore_permissions=True)
    frappe.db.commit()
    frappe.enqueue("zoomops.webhooks.process_event", queue="short", timeout=300, event=event.name)
    return _json_response({"status": "ok"})


# ---------------------------------------------------------------------------
def process_event(event):
    status, attempts = frappe.db.get_value("Zoom Webhook Event", event, ["status", "attempts"]) or (None, 0)
    if status in ("Processed", "Ignored", None):
        return
    ev = frappe.get_doc("Zoom Webhook Event", event)
    attempts = cint(attempts) + 1
    try:
        body = json.loads(ev.payload or "{}")
        handler = HANDLERS.get(body.get("event"))
        if not handler:
            result = "Ignored"
        else:
            obj = (body.get("payload") or {}).get("object") or {}
            handler(ev.zoom_account, obj, body)
            result = "Processed"
        frappe.db.set_value("Zoom Webhook Event", event,
                            {"status": result, "attempts": attempts, "processed_at": now_datetime(), "error": ""})
        frappe.db.commit()
    except ZoomTransientError as e:
        frappe.db.rollback()
        frappe.db.set_value("Zoom Webhook Event", event, {"status": "Queued", "attempts": attempts, "error": str(e)[:1000]})
        frappe.db.commit()
    except Exception:
        frappe.db.rollback()
        frappe.db.set_value("Zoom Webhook Event", event,
                            {"status": "Failed", "attempts": attempts, "error": traceback.format_exc()[-3000:]})
        frappe.db.commit()


def _client(account):
    return ZoomClient(account, actor="Zoom Webhook", origin="Webhook")


def _kind(body):
    return WEBINAR if str(body.get("event", "")).startswith("webinar.") else MEETING


def on_event_changed(account, obj, body):
    kind = _kind(body)
    zoom_id = obj.get("id")
    if not zoom_id:
        return
    client = _client(account)
    try:
        full = client.get(f"/{kind.api}/{zoom_id}")
    except ZoomAPIError as e:
        if e.not_found:
            resolve_missing(client, account, zoom_id, kind, origin="Webhook")
            return
        raise
    upsert_from_remote(account, full, origin="Webhook", client=client, kind=kind)


def on_event_deleted(account, obj, body):
    if obj.get("occurrences"):
        on_event_changed(account, obj, body)  # only some occurrences were removed
    else:
        resolve_missing(_client(account), account, obj.get("id"), _kind(body), origin="Webhook")


def on_converted(account, obj, body):
    """meeting.converted_to_webinar / webinar.converted_to_meeting"""
    target = WEBINAR if body.get("event") == "meeting.converted_to_webinar" else MEETING
    zoom_id = obj.get("id")
    if not zoom_id:
        return
    client = _client(account)
    try:
        full = client.get(f"/{target.api}/{zoom_id}")
    except ZoomAPIError as e:
        if e.not_found:
            return
        raise
    upsert_from_remote(account, full, origin="Webhook", client=client, kind=target)


def get_or_create_instance(account, obj, kind=MEETING):
    uuid = obj.get("uuid")
    if not uuid:
        return None
    name = frappe.db.get_value("Zoom Meeting Instance", {"zoom_uuid": uuid})
    if name:
        return name
    zoom_id = str(obj.get("id") or "")
    parent = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id, "event_type": kind.label}, ["name", "host"], as_dict=True) if zoom_id else None
    host = parent.host if parent else (obj.get("host_id") if frappe.db.exists("Zoom Host", obj.get("host_id") or "") else None)
    doc = frappe.get_doc(
        {
            "doctype": "Zoom Meeting Instance",
            "event_type": kind.label,
            "zoom_uuid": uuid,
            "zoom_meeting_id": zoom_id,
            kind.link_field: parent.name if parent else None,
            "zoom_account": account,
            "host": host,
            "topic": obj.get("topic"),
            "actual_start": from_zoom_time(obj.get("start_time")) or now_datetime(),
            "status": "Live",
        }
    )
    doc.insert(ignore_permissions=True)
    return doc.name


def _set_parent_status(kind, obj, status):
    zoom_id = str(obj.get("id") or "")
    if zoom_id:
        name = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id, "event_type": kind.label})
        if name:
            frappe.db.set_value(kind.doctype, name, "zoom_status", status)


def on_started(account, obj, body):
    kind = _kind(body)
    name = get_or_create_instance(account, obj, kind)
    if name and obj.get("start_time"):
        frappe.db.set_value("Zoom Meeting Instance", name, {"actual_start": from_zoom_time(obj.get("start_time")), "status": "Live"})
    _set_parent_status(kind, obj, "started")


def on_ended(account, obj, body):
    from zoomops.analytics import compute_instance_metrics

    kind = _kind(body)
    name = get_or_create_instance(account, obj, kind)
    if not name:
        return
    end = from_zoom_time(obj.get("end_time")) or now_datetime()
    frappe.db.set_value("Zoom Meeting Instance", name, {"actual_end": end, "status": "Ended"})
    open_sessions = frappe.get_all("Zoom Participant Session", filters={"meeting_instance": name, "leave_time": ["is", "not set"]}, pluck="name")
    for session in open_sessions:
        _close_session(session, end)
    compute_instance_metrics(name)
    _set_parent_status(kind, obj, "waiting")


def _participant_key(p):
    return p.get("participant_uuid") or p.get("user_id") or p.get("id") or p.get("user_name") or ""


def on_participant_joined(account, obj, body):
    kind = _kind(body)
    name = get_or_create_instance(account, obj, kind)
    p = obj.get("participant") or {}
    if not name or not p:
        return
    join_time = from_zoom_time(p.get("join_time")) or now_datetime()
    key = sha256(f"{name}|{_participant_key(p)}|{join_time}")[:40]
    if frappe.db.exists("Zoom Participant Session", {"session_key": key}):
        return
    email = p.get("email")
    inst = frappe.db.get_value("Zoom Meeting Instance", name, ["zoom_meeting"], as_dict=True)
    frappe.get_doc(
        {
            "doctype": "Zoom Participant Session",
            "meeting_instance": name,
            "zoom_meeting": inst.zoom_meeting,
            "zoom_account": account,
            "display_name": p.get("user_name"),
            "user_email": email,
            "join_time": join_time,
            "participant_user_id": p.get("id"),
            "participant_uuid": p.get("participant_uuid") or p.get("user_id"),
            "registrant_id": p.get("registrant_id"),
            "internal_user": 1 if (p.get("id") or is_internal_email(email)) else 0,
            "frappe_user": user_for_email(email),
            "source": "Webhook",
            "session_key": key,
        }
    ).insert(ignore_permissions=True)


def _close_session(session, leave_time):
    join = frappe.db.get_value("Zoom Participant Session", session, "join_time")
    duration = max(int((leave_time - join).total_seconds()), 0) if join else 0
    frappe.db.set_value("Zoom Participant Session", session, {"leave_time": leave_time, "duration_sec": duration})


def on_participant_left(account, obj, body):
    name = get_or_create_instance(account, obj, _kind(body))
    p = obj.get("participant") or {}
    if not name or not p:
        return
    leave_time = from_zoom_time(p.get("leave_time")) or now_datetime()
    filters = {"meeting_instance": name, "leave_time": ["is", "not set"]}
    puuid = p.get("participant_uuid") or p.get("user_id")
    if puuid:
        filters["participant_uuid"] = puuid
    else:
        filters["display_name"] = p.get("user_name")
    open_session = frappe.get_all("Zoom Participant Session", filters=filters, order_by="join_time desc", limit=1, pluck="name")
    if open_session:
        _close_session(open_session[0], leave_time)


def on_recording_completed(account, obj, body):
    kind = WEBINAR if cint(obj.get("type")) in WEBINAR.type_rev else MEETING
    name = get_or_create_instance(account, obj, kind)
    meeting = frappe.db.get_value("Zoom Meeting Instance", name, "zoom_meeting") if name else None
    for f in obj.get("recording_files") or []:
        file_id = f.get("id")
        if not file_id or frappe.db.exists("Zoom Recording", {"recording_file_id": file_id}):
            continue
        frappe.get_doc(
            {
                "doctype": "Zoom Recording",
                "meeting_instance": name,
                "zoom_meeting": meeting,
                "zoom_account": account,
                "recording_file_id": file_id,
                "recording_type": f.get("recording_type"),
                "file_type": f.get("file_type"),
                "file_size_mb": round((f.get("file_size") or 0) / 1048576, 1),
                "recording_start": from_zoom_time(f.get("recording_start")),
                "recording_end": from_zoom_time(f.get("recording_end")),
                "play_url": f.get("play_url"),
                "status": f.get("status"),
            }
        ).insert(ignore_permissions=True)


def on_registration(account, obj, body):
    from zoomops.webinars import sync_registrants

    name = frappe.db.get_value("Zoom Meeting", {"zoom_meeting_id": str(obj.get("id") or ""), "event_type": "Webinar"})
    if name:
        sync_registrants(name, _client(account))


def on_user_changed(account, obj, body):
    if obj.get("id"):
        ensure_host(account, obj.get("id"), client=_client(account), email=obj.get("email"))


HANDLERS = {
    "meeting.created": on_event_changed,
    "meeting.updated": on_event_changed,
    "meeting.deleted": on_event_deleted,
    "meeting.started": on_started,
    "meeting.ended": on_ended,
    "meeting.participant_joined": on_participant_joined,
    "meeting.participant_left": on_participant_left,
    "webinar.created": on_event_changed,
    "webinar.updated": on_event_changed,
    "webinar.deleted": on_event_deleted,
    "webinar.started": on_started,
    "webinar.ended": on_ended,
    "webinar.participant_joined": on_participant_joined,
    "webinar.participant_left": on_participant_left,
    "meeting.converted_to_webinar": on_converted,
    "webinar.converted_to_meeting": on_converted,
    "webinar.registration_created": on_registration,
    "webinar.registration_approved": on_registration,
    "webinar.registration_denied": on_registration,
    "webinar.registration_cancelled": on_registration,
    "recording.completed": on_recording_completed,
    "user.created": on_user_changed,
    "user.updated": on_user_changed,
}
