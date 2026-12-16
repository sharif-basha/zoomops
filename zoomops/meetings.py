"""Meeting and webinar lifecycle: push to Zoom, apply changes from Zoom, three-way conflict handling.

Meetings and webinars live in one DocType (Online Meeting) and are told apart by its
`event_type` field. A `Kind` describes what differs between them in Zoom's API
(API path, type codes, settings).
"""
import json

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from zoomops.audit import write_audit
from zoomops.exceptions import ZoomAPIError, ZoomAuthError, ZoomError, ZoomTransientError
from zoomops.utils import (
    canonical_json,
    from_zoom_time,
    get_lock,
    json_loads,
    normalize_emails,
    normalize_zoom_time,
    to_zoom_time,
    user_for_email,
)
from zoomops.zoom_client import ZoomClient

RECURRING_FIXED = "Recurring (Fixed Time)"
RECUR_MAP = {"Daily": 1, "Weekly": 2, "Monthly": 3}
RECUR_REV = {v: k for k, v in RECUR_MAP.items()}
DELETED_STATES = ("Deleted", "Deleted Remotely")
# "Completed" = a past meeting imported from Zoom's history that no longer exists as an editable meeting in Zoom
LOCKED_STATES = DELETED_STATES + ("Completed",)
APPROVAL_MAP = {"Automatically Approve": 0, "Manually Approve": 1, "No Registration": 2}
APPROVAL_REV = {v: k for k, v in APPROVAL_MAP.items()}


class Kind:
    def __init__(self, key, doctype, label, api, id_field, type_field, type_map, scheduled_types,
                 recurring_fixed_code, default_type, bool_settings, link_field, delete_params):
        self.key = key
        self.doctype = doctype
        self.label = label
        self.api = api
        self.id_field = id_field
        self.type_field = type_field
        self.type_map = type_map
        self.type_rev = {v: k for k, v in type_map.items()}
        self.scheduled_types = scheduled_types
        self.recurring_fixed_code = recurring_fixed_code
        self.default_type = default_type
        self.bool_settings = bool_settings
        self.link_field = link_field  # field name on instances / sessions / conflicts
        self.delete_params = delete_params


MEETING = Kind(
    key="meeting",
    doctype="Online Meeting",
    label="Meeting",
    api="meetings",
    id_field="zoom_meeting_id",
    type_field="meeting_type",
    type_map={"Instant": 1, "Scheduled": 2, "Recurring (No Fixed Time)": 3, RECURRING_FIXED: 8},
    scheduled_types=(2, 8),
    recurring_fixed_code=8,
    default_type=2,
    bool_settings=["host_video", "participant_video", "join_before_host", "mute_upon_entry", "waiting_room"],
    link_field="zoom_meeting",
    delete_params={"schedule_for_reminder": "true"},
)
WEBINAR = Kind(
    key="webinar",
    doctype="Online Meeting",
    label="Webinar",
    api="webinars",
    id_field="zoom_meeting_id",
    type_field="meeting_type",
    type_map={"Scheduled": 5, "Recurring (No Fixed Time)": 6, RECURRING_FIXED: 9},
    scheduled_types=(5, 9),
    recurring_fixed_code=9,
    default_type=5,
    bool_settings=["host_video", "panelists_video", "practice_session", "hd_video", "on_demand"],
    link_field="zoom_meeting",
    delete_params={"cancel_webinar_reminder": "true"},
)
KINDS = {"meeting": MEETING, "webinar": WEBINAR, "Meeting": MEETING, "Webinar": WEBINAR}

# Backwards-compatible names
TYPE_MAP = MEETING.type_map
BOOL_SETTINGS = MEETING.bool_settings


def kind_of(doc_or_key):
    """Kind for a document (by its event_type) or for a key such as 'webinar' / 'Webinar'."""
    if isinstance(doc_or_key, str):
        return KINDS.get(doc_or_key, MEETING)
    return WEBINAR if (doc_or_key.get("event_type") == "Webinar") else MEETING


# ---------------------------------------------------------------------------
# Canonical representations (flat dicts) used for hashing and merging
# ---------------------------------------------------------------------------
def _clean_recurrence(rec):
    if not rec:
        return None
    out = {}
    for key in ("type", "repeat_interval", "monthly_day", "end_times"):
        if cint(rec.get(key)):
            out[key] = cint(rec.get(key))
    if rec.get("weekly_days"):
        out["weekly_days"] = ",".join(sorted(str(rec.get("weekly_days")).replace(" ", "").split(",")))
    if rec.get("end_date_time"):
        out["end_date_time"] = normalize_zoom_time(rec.get("end_date_time"))
    return out or None


def local_recurrence(doc, kind=None):
    kind = kind or kind_of(doc)
    if doc.get(kind.type_field) != RECURRING_FIXED or not doc.recurrence_type:
        return None
    rec = {"type": RECUR_MAP[doc.recurrence_type], "repeat_interval": cint(doc.repeat_interval) or 1}
    if doc.recurrence_type == "Weekly" and doc.weekly_days:
        rec["weekly_days"] = doc.weekly_days
    if doc.recurrence_type == "Monthly" and doc.monthly_day:
        rec["monthly_day"] = cint(doc.monthly_day)
    if doc.end_date_time:
        rec["end_date_time"] = to_zoom_time(doc.end_date_time)
    elif doc.end_times:
        rec["end_times"] = cint(doc.end_times)
    return _clean_recurrence(rec)


def local_canonical(doc, kind=None):
    kind = kind or kind_of(doc)
    etype = kind.type_map.get(doc.get(kind.type_field), kind.default_type)
    data = {
        "topic": (doc.topic or "").strip(),
        "type": etype,
        "agenda": (doc.agenda or "").strip(),
        "duration": cint(doc.duration),
        "timezone": doc.timezone or "",
        "start_time": to_zoom_time(doc.start_time) if etype in kind.scheduled_types else None,
        "recurrence": local_recurrence(doc, kind) if etype == kind.recurring_fixed_code else None,
        "settings.auto_recording": doc.auto_recording or "none",
        "settings.alternative_hosts": normalize_emails(doc.alternative_hosts),
    }
    for key in kind.bool_settings:
        data["settings." + key] = bool(cint(doc.get(key)))
    if kind is WEBINAR:
        data["settings.approval_type"] = APPROVAL_MAP.get(doc.approval_type or "No Registration", 2)
    return data


def remote_canonical(obj, kind=MEETING):
    etype = cint(obj.get("type")) or kind.default_type
    settings = obj.get("settings") or {}
    data = {
        "topic": (obj.get("topic") or "").strip(),
        "type": etype,
        "agenda": (obj.get("agenda") or "").strip(),
        "duration": cint(obj.get("duration")),
        "timezone": obj.get("timezone") or "",
        "start_time": normalize_zoom_time(obj.get("start_time")) if etype in kind.scheduled_types else None,
        "recurrence": _clean_recurrence(obj.get("recurrence")) if etype == kind.recurring_fixed_code else None,
        "settings.auto_recording": settings.get("auto_recording") or "none",
        "settings.alternative_hosts": normalize_emails(settings.get("alternative_hosts")),
    }
    for key in kind.bool_settings:
        data["settings." + key] = bool(settings.get(key))
    if kind is WEBINAR:
        approval = settings.get("approval_type")
        data["settings.approval_type"] = 2 if approval is None else cint(approval)
    return data


def to_payload(flat, only_keys=None):
    """Flat canonical dict -> nested Zoom API body."""
    payload, settings = {}, {}
    for key, value in flat.items():
        if only_keys is not None and key not in only_keys:
            continue
        if key.startswith("settings."):
            settings[key.split(".", 1)[1]] = value
        elif key == "recurrence":
            if value:
                payload["recurrence"] = value
        elif key == "start_time":
            if value:
                payload["start_time"] = value
                if flat.get("timezone"):
                    payload["timezone"] = flat["timezone"]
        elif key == "timezone":
            if value:
                payload["timezone"] = value
        else:
            payload[key] = value
    if settings:
        payload["settings"] = settings
    return payload


def three_way_merge(base, local, remote, auto_merge=True):
    merged, conflicts, push_keys = {}, [], []
    remote_changed_any = False
    for key in sorted(set(base) | set(local) | set(remote)):
        b, loc, rem = base.get(key), local.get(key), remote.get(key)
        local_changed, remote_changed = loc != b, rem != b
        remote_changed_any = remote_changed_any or remote_changed
        if local_changed and remote_changed and loc != rem:
            conflicts.append(key)
            merged[key] = loc
        elif local_changed:
            merged[key] = loc
            if loc != rem:
                push_keys.append(key)
        else:
            merged[key] = rem
    if not auto_merge and push_keys and remote_changed_any and not conflicts:
        conflicts = list(push_keys)
    return merged, conflicts, push_keys


# ---------------------------------------------------------------------------
# Hosts
# ---------------------------------------------------------------------------
USER_TYPES = {1: "Basic", 2: "Licensed", 4: "Unassigned", 99: "None"}


def upsert_host(account, user):
    """Create or update a Meeting Host from a Zoom user object."""
    zoom_user_id = user.get("id")
    if not zoom_user_id:
        return None
    email = user.get("email")
    values = {
        "zoom_account": account,
        "email": email,
        "first_name": user.get("first_name"),
        "last_name": user.get("last_name"),
        "display_name": user.get("display_name")
        or " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p)
        or email,
        "user_type": USER_TYPES.get(cint(user.get("type")), "Other"),
        "status": user.get("status"),
        "last_synced_at": now_datetime(),
    }
    if frappe.db.exists("Meeting Host", zoom_user_id):
        doc = frappe.get_doc("Meeting Host", zoom_user_id)
        compare = {k: v for k, v in values.items() if k != "last_synced_at"}
        new_user = None if doc.frappe_user else user_for_email(email)
        if any(str(doc.get(k) or "") != str(v or "") for k, v in compare.items()) or new_user:
            doc.update(values)
            if new_user:
                doc.frappe_user = new_user
            doc.save(ignore_permissions=True)
        else:
            frappe.db.set_value("Meeting Host", zoom_user_id, "last_synced_at", values["last_synced_at"], update_modified=False)
    else:
        doc = frappe.get_doc({"doctype": "Meeting Host", "zoom_user_id": zoom_user_id, "frappe_user": user_for_email(email), **values})
        doc.insert(ignore_permissions=True)
    return doc.name


def ensure_host(account, host_id, client=None, email=None):
    if not host_id:
        return None
    if frappe.db.exists("Meeting Host", host_id):
        return host_id
    user = None
    if client:
        try:
            user = client.get(f"/users/{host_id}")
        except ZoomError:
            user = None
    return upsert_host(account, user or {"id": host_id, "email": email, "type": 2})


# ---------------------------------------------------------------------------
# Apply Zoom data to a local document
# ---------------------------------------------------------------------------
def apply_remote_to_doc(doc, obj, client=None):
    kind = kind_of(doc)
    etype = cint(obj.get("type")) or kind.default_type
    settings = obj.get("settings") or {}
    doc.topic = obj.get("topic") or doc.topic
    doc.agenda = obj.get("agenda") or ""
    doc.duration = cint(obj.get("duration")) or doc.duration or 60
    doc.timezone = obj.get("timezone") or doc.timezone
    doc.set(kind.type_field, kind.type_rev.get(etype, kind.type_rev[kind.default_type]))
    if obj.get("start_time") and etype in kind.scheduled_types:
        doc.start_time = from_zoom_time(obj.get("start_time"))
    for key in kind.bool_settings:
        doc.set(key, 1 if settings.get(key) else 0)
    doc.auto_recording = settings.get("auto_recording") or "none"
    doc.alternative_hosts = settings.get("alternative_hosts") or ""
    if kind is WEBINAR:
        approval = settings.get("approval_type")
        doc.approval_type = APPROVAL_REV.get(2 if approval is None else cint(approval), "No Registration")
        doc.registration_url = obj.get("registration_url") or settings.get("registration_url") or ""

    rec = obj.get("recurrence") if etype == kind.recurring_fixed_code else None
    if rec:
        doc.recurrence_type = RECUR_REV.get(cint(rec.get("type")), "")
        doc.repeat_interval = cint(rec.get("repeat_interval")) or 1
        doc.weekly_days = rec.get("weekly_days") or ""
        doc.monthly_day = cint(rec.get("monthly_day"))
        doc.end_times = cint(rec.get("end_times"))
        doc.end_date_time = from_zoom_time(rec.get("end_date_time"))

    doc.set(kind.id_field, str(obj.get("id")))
    doc.zoom_uuid = obj.get("uuid") or doc.zoom_uuid
    doc.join_url = obj.get("join_url") or doc.join_url
    doc.zoom_status = obj.get("status") or doc.zoom_status
    host = ensure_host(doc.zoom_account, obj.get("host_id"), client=client, email=obj.get("host_email"))
    if host:
        doc.host = host
    password = obj.get("password")
    if password and (doc.is_new() or doc.get_password("passcode", raise_exception=False) != password):
        doc.passcode = password
    doc.settings_json = json.dumps(settings, indent=1)
    doc.occurrences_json = json.dumps(obj.get("occurrences") or [], indent=1)


def _save_from_sync(doc):
    doc.flags.zoomops_from_sync = True
    doc.flags.ignore_permissions = True
    doc.flags.ignore_mandatory = True
    doc.save()


def _mark_synced(doc, obj):
    doc.base_snapshot = canonical_json(remote_canonical(obj, kind_of(doc)))
    doc.sync_status = "Synced"
    doc.sync_error = ""
    doc.last_synced_at = now_datetime()


def _after_remote_write(doc, client, pushing):
    """Kind-specific follow-up (webinar panelists). Returns True if the doc changed."""
    if kind_of(doc) is not WEBINAR or not client or not doc.get(WEBINAR.id_field):
        return False
    from zoomops.webinars import pull_panelists, push_panelists

    return push_panelists(doc, client) if pushing else pull_panelists(doc, client)


# ---------------------------------------------------------------------------
# Outbound: Desk -> Zoom
# ---------------------------------------------------------------------------
def enqueue_push(name, action="sync", doctype="Online Meeting"):
    frappe.enqueue(
        "zoomops.meetings.push_record",
        queue="short",
        timeout=300,
        doctype=doctype,
        name=name,
        action=action,
        enqueue_after_commit=True,
    )


def push_meeting(meeting, action="sync"):
    """Kept for jobs queued by version 0.1.0."""
    push_record("Online Meeting", meeting, action)


def push_record(doctype, name, action="sync"):
    from zoomops.google_meet import is_google

    if is_google(frappe.db.get_value(doctype, name, "zoom_account")):
        from zoomops.google_meet import push_record as google_push

        return google_push(doctype, name, action)
    lock = get_lock(f"{doctype}:{name}", timeout=180, blocking_timeout=120)
    if not lock.acquire():
        raise ZoomTransientError(f"{doctype} {name} is locked by another sync; will retry")
    creating = None
    try:
        row = frappe.db.get_value(doctype, name, ["zoom_account", "zoom_meeting_id"], as_dict=True)
        if row and not row.zoom_meeting_id and action != "delete":
            creating = create_lock(row.zoom_account)  # held through the commit (see create_lock)
            if not creating.acquire():
                raise ZoomTransientError(f"{doctype} {name}: account busy importing; will retry")
        _push(doctype, name, action)
        frappe.db.commit()
    finally:
        for held in (creating, lock):
            if held is None:
                continue
            try:
                held.release()
            except Exception:
                pass


def _push(doctype, name, action):
    if not frappe.db.exists(doctype, name):
        return
    doc = frappe.get_doc(doctype, name)
    kind = kind_of(doc)
    if doc.sync_status in LOCKED_STATES:
        return
    if doc.sync_status == "Conflict" and action != "delete":
        return
    client = ZoomClient(doc.zoom_account, actor=doc.modified_by, origin="Desk")
    cid = client.correlation_id
    zoom_id = doc.get(kind.id_field)
    try:
        if action == "delete" or doc.pending_action == "Delete":
            if zoom_id:
                try:
                    client.delete(f"/{kind.api}/{zoom_id}", params=kind.delete_params)
                except ZoomAPIError as e:
                    if not e.not_found:
                        raise
            doc.sync_status = "Deleted"
            doc.pending_action = ""
            doc.sync_error = ""
            doc.last_synced_at = now_datetime()
            _save_from_sync(doc)
            write_audit(f"{kind.label} Cancelled in Zoom", doctype, doc.name, doc.zoom_account,
                        before=local_canonical(doc), after=None, origin="Desk", correlation_id=cid)
            return

        if not zoom_id:
            host_id = frappe.db.get_value("Meeting Host", doc.host, "zoom_user_id")
            payload = to_payload(local_canonical(doc))
            passcode = doc.get_password("passcode", raise_exception=False)
            if passcode:
                payload["password"] = passcode
            created = client.post(f"/users/{host_id}/{kind.api}", json_body=payload)
            apply_remote_to_doc(doc, created, client=client)
            _mark_synced(doc, created)
            _after_remote_write(doc, client, pushing=True)
            _save_from_sync(doc)
            write_audit(f"{kind.label} Created in Zoom", doctype, doc.name, doc.zoom_account,
                        before=None, after=remote_canonical(created, kind), origin="Desk", correlation_id=cid)
            return

        remote = client.get(f"/{kind.api}/{zoom_id}")
        remote_flat = remote_canonical(remote, kind)
        base = json_loads(doc.base_snapshot, None) or remote_flat
        local_flat = local_canonical(doc)
        auto_merge = cint(frappe.db.get_single_value("ZoomOps Settings", "enable_auto_merge") or 0)
        merged, conflicts, push_keys = three_way_merge(base, local_flat, remote_flat, auto_merge=bool(auto_merge))

        if conflicts:
            create_conflict(doc, base, local_flat, remote_flat, conflicts)
            return

        if push_keys:
            payload = to_payload(merged, only_keys=set(push_keys))
            passcode = doc.get_password("passcode", raise_exception=False)
            if passcode and passcode != remote.get("password"):
                payload["password"] = passcode
            client.patch(f"/{kind.api}/{zoom_id}", json_body=payload)
            remote = client.get(f"/{kind.api}/{zoom_id}")
        apply_remote_to_doc(doc, remote, client=client)
        _mark_synced(doc, remote)
        _after_remote_write(doc, client, pushing=True)
        _save_from_sync(doc)
        if push_keys:
            write_audit(f"{kind.label} Updated in Zoom", doctype, doc.name, doc.zoom_account,
                        before=remote_flat, after=remote_canonical(remote, kind), origin="Desk", correlation_id=cid)
    except ZoomTransientError as e:
        frappe.db.rollback()
        frappe.db.set_value(doctype, name, {"sync_status": "Pending", "sync_error": str(e)[:500]}, update_modified=False)
    except (ZoomAPIError, ZoomAuthError) as e:
        frappe.db.rollback()
        if isinstance(e, ZoomAPIError) and e.not_found and zoom_id:
            resolve_missing(client, doc.zoom_account, zoom_id, kind, origin="Desk")
            return
        frappe.db.set_value(doctype, name, {"sync_status": "Failed", "sync_error": str(e)[:500]})
        write_audit(f"{kind.label} Sync Failed", doctype, name, doc.zoom_account,
                    after={"error": str(e), "status": getattr(e, "status", None)}, origin="Desk", correlation_id=cid)


def create_conflict(doc, base, local_flat, remote_flat, fields):
    kind = kind_of(doc)
    if not frappe.db.exists("Meeting Sync Conflict", {kind.link_field: doc.name, "status": "Open"}):
        frappe.get_doc(
            {
                "doctype": "Meeting Sync Conflict",
                kind.link_field: doc.name,
                "zoom_account": doc.zoom_account,
                "status": "Open",
                "conflicting_fields": ", ".join(fields),
                "local_snapshot": json.dumps(local_flat, indent=1),
                "remote_snapshot": json.dumps(remote_flat, indent=1),
                "base_snapshot": json.dumps(base, indent=1),
            }
        ).insert(ignore_permissions=True)
    frappe.db.set_value(
        kind.doctype,
        doc.name,
        {"sync_status": "Conflict", "sync_error": _("Changed in both Desk and Zoom: {0}").format(", ".join(fields))},
    )
    write_audit("Sync Conflict Detected", kind.doctype, doc.name, doc.zoom_account,
                before=remote_flat, after=local_flat, origin="System")
    notify_account_admins(doc.zoom_account, _("Zoom sync conflict on {0}").format(doc.topic), kind.doctype, doc.name)


def notify_account_admins(account, subject, doctype, name):
    users = frappe.get_all("Meeting Account Admin", filters={"parent": account, "parenttype": "Meeting Account"}, pluck="user")
    for user in set(users):
        try:
            frappe.get_doc(
                {
                    "doctype": "Notification Log",
                    "for_user": user,
                    "type": "Alert",
                    "subject": subject,
                    "document_type": doctype,
                    "document_name": name,
                }
            ).insert(ignore_permissions=True)
        except Exception:
            frappe.log_error(title="ZoomOps: could not notify account admin")


# ---------------------------------------------------------------------------
# Inbound: Zoom -> Desk
# ---------------------------------------------------------------------------
def upsert_from_remote(account, obj, origin="Webhook", client=None, kind="meeting"):
    kind = KINDS[kind] if isinstance(kind, str) else kind
    zoom_id = str(obj.get("id"))
    name = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id, "event_type": kind.label})
    remote_flat = remote_canonical(obj, kind)

    if name:
        lock = get_lock(f"{kind.doctype}:{name}", timeout=120, blocking_timeout=60)
        if not lock.acquire():
            raise ZoomTransientError(f"{kind.doctype} {name} is locked; will retry")
        try:
            doc = frappe.get_doc(kind.doctype, name)
            if doc.sync_status == "Pending":
                enqueue_push(doc.name, doctype=kind.doctype)  # the push merges both sides
                return doc.name
            if doc.sync_status in DELETED_STATES or doc.sync_status in ("Conflict", "Failed"):
                # Failed = a Desk edit Zoom rejected; keep it for the user to fix instead of overwriting it
                return doc.name
            if doc.sync_status == "Completed":  # history record, but the meeting still exists in Zoom: refresh it
                apply_remote_to_doc(doc, obj, client=client)
                _mark_synced(doc, obj)
                _save_from_sync(doc)
                return doc.name
            if (json_loads(doc.base_snapshot, {}) == remote_flat
                    and local_canonical(doc) == remote_flat
                    and doc.join_url == obj.get("join_url")):
                if _after_remote_write(doc, client, pushing=False):
                    _save_from_sync(doc)
                else:
                    frappe.db.set_value(kind.doctype, doc.name, "last_synced_at", now_datetime(), update_modified=False)
                return doc.name  # echo of our own change, nothing new
            before = local_canonical(doc)
            apply_remote_to_doc(doc, obj, client=client)
            _mark_synced(doc, obj)
            _after_remote_write(doc, client, pushing=False)
            _save_from_sync(doc)
            write_audit(f"{kind.label} Updated from Zoom", kind.doctype, doc.name, account,
                        before=before, after=remote_flat, origin=origin)
            return doc.name
        finally:
            try:
                lock.release()
            except Exception:
                pass

    converted = _convert_in_place(account, obj, kind, client, origin)
    if converted:
        return converted

    lock = create_lock(account)
    if not lock.acquire():
        raise ZoomTransientError(f"Another process is creating meetings in {account}; will retry")
    try:
        # A Desk push may have created this meeting in Zoom moments ago. Commit so the next read sees
        # what other jobs have committed (a plain read in an open transaction sees an older snapshot).
        # No row locks here: a locking read could block that push from saving the Zoom ID it just got.
        frappe.db.commit()
        existing = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id})
        if existing:
            return existing
        return _create_from_remote(account, obj, kind, client, origin, remote_flat)
    finally:
        try:
            lock.release()
        except Exception:
            pass


def create_lock(account):
    """Held while a meeting is created in Zoom from Desk and while a Zoom meeting is imported,
    so the sync never imports a Desk meeting a second time while its push is still saving."""
    return get_lock(f"zoom-create:{account}", timeout=300, blocking_timeout=120)


def _create_from_remote(account, obj, kind, client, origin, remote_flat):
    doc = frappe.new_doc(kind.doctype)
    doc.event_type = kind.label
    doc.zoom_account = account
    doc.source = "Zoom"
    apply_remote_to_doc(doc, obj, client=client)
    if not doc.host:
        return None
    _mark_synced(doc, obj)
    _after_remote_write(doc, client, pushing=False)
    doc.flags.zoomops_from_sync = True
    doc.insert(ignore_permissions=True, ignore_mandatory=True)
    write_audit(f"{kind.label} Imported from Zoom", kind.doctype, doc.name, account, before=None, after=remote_flat, origin=origin)
    return doc.name


def upsert_meeting_from_remote(account, meeting, origin="Webhook", client=None):
    return upsert_from_remote(account, meeting, origin=origin, client=client, kind="meeting")


def _convert_in_place(account, obj, kind, client, origin):
    """Zoom converted a meeting to a webinar (or back) and kept its ID: update the same record."""
    other = WEBINAR if kind is MEETING else MEETING
    zoom_id = str(obj.get("id"))
    name = frappe.db.get_value(kind.doctype, {kind.id_field: zoom_id, "event_type": other.label})
    if not name:
        return None
    doc = frappe.get_doc(kind.doctype, name)
    before = {"type": doc.event_type, "topic": doc.topic, "start_time": str(doc.start_time or ""),
              "sync_status": doc.sync_status}
    doc.event_type = kind.label
    if kind is MEETING:  # webinar-only data does not apply any more
        doc.set("panelists", [])
        doc.approval_type = "No Registration"
        doc.registration_url = ""
    apply_remote_to_doc(doc, obj, client=client)
    _mark_synced(doc, obj)
    doc.pending_action = ""
    _after_remote_write(doc, client, pushing=False)
    _save_from_sync(doc)
    write_audit(f"Converted from {other.label} to {kind.label} in Zoom", kind.doctype, doc.name, account,
                before=before,
                after={"type": doc.event_type, "topic": doc.topic, "start_time": str(doc.start_time or ""),
                       "sync_status": doc.sync_status},
                origin=origin)
    return doc.name


def resolve_missing(client, account, zoom_id, kind, origin="Scheduler"):
    """Zoom no longer has this ID as `kind`. If it now exists as the other kind (converted), follow it;
    otherwise mark it deleted. Returns "converted" or "deleted"."""
    kind = KINDS[kind] if isinstance(kind, str) else kind
    other = WEBINAR if kind is MEETING else MEETING
    try:
        obj = client.get(f"/{other.api}/{zoom_id}")
    except ZoomAPIError:
        obj = None
    except ZoomError:
        obj = None
    if obj and str(obj.get("id")) == str(zoom_id):
        upsert_from_remote(account, obj, origin=origin, client=client, kind=other)
        return "converted"
    mark_deleted_remotely(zoom_id, origin=origin, kind=kind.key)
    return "deleted"


def mark_deleted_remotely(zoom_id, origin="Webhook", kind="meeting"):
    kind = KINDS[kind] if isinstance(kind, str) else kind
    name = frappe.db.get_value(kind.doctype, {kind.id_field: str(zoom_id), "event_type": kind.label})
    if not name:
        return
    status, account = frappe.db.get_value(kind.doctype, name, ["sync_status", "zoom_account"])
    if status in DELETED_STATES:
        return
    frappe.db.set_value(kind.doctype, name, {"sync_status": "Deleted Remotely", "sync_error": "", "pending_action": ""})
    write_audit(f"{kind.label} Deleted in Zoom", kind.doctype, name, account, before={"sync_status": status},
                after={"sync_status": "Deleted Remotely"}, origin=origin)


# ---------------------------------------------------------------------------
# Conflict resolution
# ---------------------------------------------------------------------------
def resolve_conflict(conflict_name, resolution):
    conflict = frappe.get_doc("Meeting Sync Conflict", conflict_name)
    if conflict.status != "Open":
        frappe.throw(_("This conflict is already resolved."))
    doc = frappe.get_doc("Online Meeting", conflict.zoom_meeting)
    kind = kind_of(doc)
    from zoomops.google_meet import is_google

    if is_google(doc.zoom_account):
        from zoomops.google_meet import resolve_conflict as google_resolve

        google_resolve(conflict, doc, resolution)
    elif resolution == "Keep Remote":
        client = ZoomClient(doc.zoom_account, origin="Desk")
        remote = client.get(f"/{kind.api}/{doc.get(kind.id_field)}")
        apply_remote_to_doc(doc, remote, client=client)
        _mark_synced(doc, remote)
        _save_from_sync(doc)
    elif resolution == "Keep Local":
        # Treat Zoom's current state as the base, so every local difference is pushed.
        client = ZoomClient(doc.zoom_account, origin="Desk")
        remote = client.get(f"/{kind.api}/{doc.get(kind.id_field)}")
        doc.base_snapshot = canonical_json(remote_canonical(remote, kind))
        doc.sync_status = "Pending"
        doc.sync_error = ""
        _save_from_sync(doc)
        enqueue_push(doc.name, doctype=kind.doctype)
    else:
        frappe.throw(_("Unknown resolution {0}").format(resolution))

    conflict.status = "Resolved"
    conflict.resolution = resolution
    conflict.resolved_by = frappe.session.user
    conflict.resolved_on = now_datetime()
    conflict.flags.ignore_permissions = True
    conflict.save()
    write_audit("Sync Conflict Resolved", kind.doctype, doc.name, doc.zoom_account,
                after={"conflict": conflict.name, "resolution": resolution}, origin="Desk")
    return doc.name
