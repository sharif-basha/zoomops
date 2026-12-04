"""Webinar-specific features: panelists and registrants."""
import frappe
from frappe import _
from frappe.utils import now_datetime

from zoomops.audit import write_audit
from zoomops.exceptions import ZoomAPIError
from zoomops.utils import canonical_json, from_zoom_time
from zoomops.zoom_client import ZoomClient

STATUS_MAP = {"approved": "Approved", "pending": "Pending", "denied": "Denied"}


# ---------------------------------------------------------------------------
# Panelists
# ---------------------------------------------------------------------------
def panelists_signature(doc):
    rows = sorted(
        [(row.email or "").strip().lower(), (row.panelist_name or "").strip()]
        for row in (doc.get("panelists") or [])
        if row.email
    )
    return canonical_json(rows)


def _remote_panelists(client, webinar_id):
    try:
        return client.get(f"/webinars/{webinar_id}/panelists").get("panelists") or []
    except ZoomAPIError as e:
        if e.status in (400, 404):
            return []
        raise


def _fill_rows_from_remote(doc, remote):
    """Copy Zoom's panelist ids and join links into the child rows. Returns True if anything changed."""
    by_email = {(p.get("email") or "").lower(): p for p in remote}
    changed = False
    for row in doc.get("panelists") or []:
        p = by_email.get((row.email or "").lower())
        if not p:
            continue
        for field, value in (("zoom_panelist_id", p.get("id")), ("join_url", p.get("join_url"))):
            if value and row.get(field) != value:
                row.set(field, value)
                changed = True
    return changed


def push_panelists(doc, client):
    """Make Zoom's panelist list match the Desk table."""
    webinar_id = doc.zoom_meeting_id
    remote = _remote_panelists(client, webinar_id)
    remote_by_email = {(p.get("email") or "").lower(): p for p in remote}
    local = {(row.email or "").strip().lower(): row for row in doc.get("panelists") or [] if row.email}

    to_add = [{"name": row.panelist_name or email, "email": email} for email, row in local.items() if email not in remote_by_email]
    to_remove = [p for email, p in remote_by_email.items() if email not in local]
    if to_add:
        client.post(f"/webinars/{webinar_id}/panelists", json_body={"panelists": to_add})
    for p in to_remove:
        if p.get("id"):
            client.delete(f"/webinars/{webinar_id}/panelists/{p['id']}")
    if to_add or to_remove:
        remote = _remote_panelists(client, webinar_id)
        write_audit("Webinar Panelists Updated", "Zoom Meeting", doc.name, doc.zoom_account,
                    after={"added": [p["email"] for p in to_add], "removed": [p.get("email") for p in to_remove]},
                    origin="Desk")
    changed = _fill_rows_from_remote(doc, remote)
    doc.panelists_snapshot = panelists_signature(doc)
    return changed or bool(to_add or to_remove)


def pull_panelists(doc, client):
    """Make the Desk table match Zoom (used when Zoom is the source of the change)."""
    remote = _remote_panelists(client, doc.zoom_meeting_id)
    remote_sig = canonical_json(sorted([(p.get("email") or "").strip().lower(), (p.get("name") or "").strip()] for p in remote))
    if remote_sig == panelists_signature(doc):
        changed = _fill_rows_from_remote(doc, remote)
        doc.panelists_snapshot = remote_sig
        return changed
    doc.set("panelists", [])
    for p in remote:
        doc.append(
            "panelists",
            {
                "panelist_name": p.get("name") or p.get("email"),
                "email": p.get("email"),
                "join_url": p.get("join_url"),
                "zoom_panelist_id": p.get("id"),
            },
        )
    doc.panelists_snapshot = panelists_signature(doc)
    return True


# ---------------------------------------------------------------------------
# Registrants
# ---------------------------------------------------------------------------
def _upsert_registrant(webinar, account, r, status):
    key = f"{webinar}|{r.get('id')}"
    values = {
        "zoom_webinar": webinar,
        "zoom_account": account,
        "registrant_id": r.get("id"),
        "first_name": r.get("first_name"),
        "last_name": r.get("last_name"),
        "full_name": " ".join(p for p in (r.get("first_name"), r.get("last_name")) if p) or r.get("email"),
        "email": r.get("email"),
        "status": STATUS_MAP.get(status, "Pending"),
        "join_url": r.get("join_url"),
        "registered_at": from_zoom_time(r.get("create_time")),
    }
    name = frappe.db.get_value("Zoom Webinar Registrant", {"registrant_key": key})
    if name:
        frappe.db.set_value("Zoom Webinar Registrant", name, values, update_modified=False)
    else:
        frappe.get_doc({"doctype": "Zoom Webinar Registrant", "registrant_key": key, **values}).insert(ignore_permissions=True)


def update_registrant_counts(webinar):
    total = frappe.db.count("Zoom Webinar Registrant", {"zoom_webinar": webinar, "status": ["in", ["Approved", "Pending"]]})
    pending = frappe.db.count("Zoom Webinar Registrant", {"zoom_webinar": webinar, "status": "Pending"})
    frappe.db.set_value("Zoom Meeting", webinar, {"registrants_total": total, "registrants_pending": pending}, update_modified=False)


def sync_registrants(webinar, client=None):
    doc = frappe.get_doc("Zoom Meeting", webinar)
    if doc.event_type != "Webinar" or not doc.zoom_meeting_id or doc.approval_type == "No Registration":
        return 0
    client = client or ZoomClient(doc.zoom_account, actor="Administrator", origin="Scheduler")
    count = 0
    for status in ("approved", "pending", "denied"):
        try:
            rows = list(client.paginate(f"/webinars/{doc.zoom_meeting_id}/registrants", "registrants", {"status": status}))
        except ZoomAPIError:
            continue  # registration not enabled on this webinar
        for r in rows:
            _upsert_registrant(webinar, doc.zoom_account, r, status)
            count += 1
    update_registrant_counts(webinar)
    return count


def update_registrant_status(registrant_names, action):
    """action: approve | deny"""
    if action not in ("approve", "deny"):
        frappe.throw(_("Unknown action {0}").format(action))
    rows = frappe.get_all(
        "Zoom Webinar Registrant",
        filters={"name": ["in", registrant_names]},
        fields=["name", "zoom_webinar", "registrant_id", "email"],
    )
    by_webinar = {}
    for r in rows:
        by_webinar.setdefault(r.zoom_webinar, []).append(r)
    for webinar, regs in by_webinar.items():
        w = frappe.get_doc("Zoom Meeting", webinar)
        w.check_permission("write")
        client = ZoomClient(w.zoom_account, origin="Desk")
        for i in range(0, len(regs), 30):
            batch = regs[i:i + 30]
            client.put(
                f"/webinars/{w.zoom_meeting_id}/registrants/status",
                json_body={"action": action, "registrants": [{"id": r.registrant_id, "email": r.email} for r in batch]},
            )
        for r in regs:
            frappe.db.set_value("Zoom Webinar Registrant", r.name, "status", "Approved" if action == "approve" else "Denied")
        update_registrant_counts(webinar)
        write_audit(f"Webinar Registrants {'Approved' if action == 'approve' else 'Denied'}", "Zoom Meeting", webinar,
                    w.zoom_account, after={"emails": [r.email for r in regs]}, origin="Desk")
    return len(rows)


def add_registrant(webinar, email, first_name, last_name=None):
    w = frappe.get_doc("Zoom Meeting", webinar)
    w.check_permission("write")
    if w.event_type != "Webinar":
        frappe.throw(_("Registrants exist only for webinars."))
    if not w.zoom_meeting_id:
        frappe.throw(_("Save the webinar and wait until it is synced with Zoom first."))
    if w.approval_type == "No Registration":
        frappe.throw(_("Registration is turned off for this webinar."))
    client = ZoomClient(w.zoom_account, origin="Desk")
    body = {"email": email, "first_name": first_name}
    if last_name:
        body["last_name"] = last_name
    result = client.post(f"/webinars/{w.zoom_meeting_id}/registrants", json_body=body)
    write_audit("Webinar Registrant Added", "Zoom Meeting", webinar, w.zoom_account, after={"email": email}, origin="Desk")
    sync_registrants(webinar, client)
    return result.get("join_url")


def sync_upcoming_registrants(account, client):
    webinars = frappe.get_all(
        "Zoom Meeting",
        filters={
            "event_type": "Webinar",
            "zoom_account": account,
            "zoom_meeting_id": ["is", "set"],
            "approval_type": ["!=", "No Registration"],
            "sync_status": ["not in", ["Deleted", "Deleted Remotely"]],
            "end_time": [">", now_datetime()],
        },
        pluck="name",
    )
    for name in webinars:
        sync_registrants(name, client)
