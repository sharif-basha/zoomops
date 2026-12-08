"""Webinar-specific features: panelists and registrants."""
import csv
import io
import re

import frappe
from frappe import _
from frappe.utils import now_datetime

from zoomops.audit import write_audit
from zoomops.exceptions import ZoomAPIError
from zoomops.utils import canonical_json, from_zoom_time
from zoomops.zoom_client import ZoomClient

STATUS_MAP = {"approved": "Approved", "pending": "Pending", "denied": "Denied"}
PANELIST_BATCH = 30
EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")
NAME_HEADERS = {"name", "panelist", "panelist name", "full name", "speaker", "speaker name"}
EMAIL_HEADERS = {"email", "e-mail", "email id", "email address", "mail"}


# ---------------------------------------------------------------------------
# Panelist import (paste or CSV / Excel)
# ---------------------------------------------------------------------------
def _split_line(line):
    for sep in ("\t", ";", ","):
        if sep in line:
            return [c.strip().strip('"') for c in next(csv.reader([line], delimiter=sep))]
    return [line.strip()]


def parse_panelist_rows(rows):
    """rows: list of cell lists. Returns (panelists, errors).

    Accepts a header row (any column order, e.g. "Name, Email") or plain rows of
    "name, email" / "email, name" / "email". Duplicate emails are kept once.
    """
    rows = [[str(c or "").strip() for c in r] for r in rows if any(str(c or "").strip() for c in r)]
    if not rows:
        return [], []
    name_idx = email_idx = None
    header = [c.lower() for c in rows[0]]
    if any(h in EMAIL_HEADERS for h in header):
        email_idx = next(i for i, h in enumerate(header) if h in EMAIL_HEADERS)
        name_idx = next((i for i, h in enumerate(header) if h in NAME_HEADERS), None)
        rows = rows[1:]
    out, errors, seen = [], [], set()
    for n, r in enumerate(rows, start=1):
        if email_idx is not None and email_idx < len(r) and EMAIL_RE.match(r[email_idx]):
            email = r[email_idx]
            name = r[name_idx] if name_idx is not None and name_idx < len(r) else ""
        else:
            emails = [c for c in r if EMAIL_RE.match(c)]
            email = emails[0] if emails else ""
            others = [c for c in r if c and c != email]
            name = others[0] if others else ""
        email = email.strip().lower()
        if not EMAIL_RE.match(email):
            errors.append(_("Row {0}: no valid email in {1}").format(n, ", ".join(r)))
            continue
        if email in seen:
            continue
        seen.add(email)
        out.append({"panelist_name": (name or email.split("@")[0]).strip()[:140], "email": email})
    return out, errors


def read_panelist_source(text=None, file_url=None):
    rows = []
    if text:
        rows += [_split_line(line) for line in text.splitlines()]
    if file_url:
        file_doc = frappe.get_doc("File", {"file_url": file_url})
        if file_url.lower().endswith((".xlsx", ".xls")):
            from frappe.utils.xlsxutils import read_xlsx_file_from_attached_file

            rows += read_xlsx_file_from_attached_file(file_url=file_url) or []
        else:
            content = file_doc.get_content()
            if isinstance(content, bytes):
                content = content.decode("utf-8-sig", errors="replace")
            sample = content[:2000]
            delimiter = "\t" if "\t" in sample else (";" if sample.count(";") > sample.count(",") else ",")
            rows += list(csv.reader(io.StringIO(content), delimiter=delimiter))
        file_doc.delete(ignore_permissions=True)  # the upload was only a vehicle for the list
    return parse_panelist_rows(rows)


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


def _format_zoom_id(zoom_id):
    digits = "".join(ch for ch in str(zoom_id or "") if ch.isdigit())
    if len(digits) == 11:
        return f"{digits[:3]} {digits[3:7]} {digits[7:]}"
    if len(digits) == 10:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return digits or str(zoom_id or "")


def _when(doc):
    from frappe.utils import get_datetime, get_system_timezone

    if doc.meeting_type == "Recurring (No Fixed Time)" or not doc.start_time:
        return _("Any time (recurring webinar with no fixed time)")
    start = get_datetime(doc.start_time)
    text = f"{start.strftime('%a, %d %b %Y, %I:%M %p')} ({get_system_timezone()})"
    if doc.meeting_type == "Recurring (Fixed Time)" and doc.recurrence_type:
        text += " · " + _("repeats {0}").format(_(doc.recurrence_type).lower())
    return text


def _dial_in(doc, limit=3):
    import json as _json

    try:
        numbers = (_json.loads(doc.settings_json or "{}") or {}).get("global_dial_in_numbers") or []
    except ValueError:
        numbers = []
    lines = []
    for n in numbers[:limit]:
        label = n.get("city") or n.get("country_name") or n.get("country") or ""
        if n.get("number"):
            lines.append(f"    {n.get('number')}{' (' + label + ')' if label else ''}")
    return lines


def panelist_invitation(doc, row):
    """Full invitation text for one panelist, like Zoom's own panelist invitation."""
    passcode = doc.get_password("passcode", raise_exception=False) if doc.get("passcode") else None
    host = frappe.db.get_value("Zoom Host", doc.host, "display_name") if doc.host else None
    lines = [
        _("Dear {0},").format(row.panelist_name or row.email),
        "",
        (_("{0} invites you to be a panelist for this Zoom webinar.").format(host) if host
         else _("You are invited to be a panelist for this Zoom webinar.")),
        "",
        _("Topic: {0}").format(doc.topic or ""),
        _("When: {0}").format(_when(doc)),
        "",
        _("Join as a panelist (this link is personal to {0}, please do not share it):").format(row.email),
        row.join_url or _("(link appears after the webinar is synced with Zoom)"),
        "",
        _("Webinar ID: {0}").format(_format_zoom_id(doc.zoom_meeting_id)),
    ]
    if passcode:
        lines.append(_("Passcode: {0}").format(passcode))
    dial = _dial_in(doc)
    if dial:
        lines += ["", _("Dial in by phone:")] + dial
    return "\n".join(lines)


def _fill_rows_from_remote(doc, remote):
    """Copy Zoom's panelist ids and join links into the child rows and build each full invitation.
    Returns True if anything changed."""
    by_email = {(p.get("email") or "").lower(): p for p in remote}
    changed = False
    for row in doc.get("panelists") or []:
        p = by_email.get((row.email or "").lower())
        if p:
            for field, value in (("zoom_panelist_id", p.get("id")), ("join_url", p.get("join_url"))):
                if value and row.get(field) != value:
                    row.set(field, value)
                    changed = True
        if row.join_url:
            text = panelist_invitation(doc, row)
            if row.get("invitation") != text:
                row.invitation = text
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
    for i in range(0, len(to_add), PANELIST_BATCH):  # Zoom limits panelists per request
        client.post(f"/webinars/{webinar_id}/panelists", json_body={"panelists": to_add[i:i + PANELIST_BATCH]})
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
    for row in doc.panelists:
        if row.join_url:
            row.invitation = panelist_invitation(doc, row)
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
        current = frappe.db.get_value("Zoom Webinar Registrant", name, list(values), as_dict=True)
        changes = {k: v for k, v in values.items() if str(current.get(k) if current.get(k) is not None else "")
                   != str(v if v is not None else "")}
        if changes:
            frappe.db.set_value("Zoom Webinar Registrant", name, changes)
    else:
        frappe.get_doc({"doctype": "Zoom Webinar Registrant", "registrant_key": key, **values}).insert(ignore_permissions=True)


def update_registrant_counts(webinar):
    total = frappe.db.count("Zoom Webinar Registrant", {"zoom_webinar": webinar, "status": ["in", ["Approved", "Pending"]]})
    pending = frappe.db.count("Zoom Webinar Registrant", {"zoom_webinar": webinar, "status": "Pending"})
    current = frappe.db.get_value("Zoom Meeting", webinar, ["registrants_total", "registrants_pending"], as_dict=True) or {}
    if (current.get("registrants_total"), current.get("registrants_pending")) != (total, pending):
        frappe.db.set_value("Zoom Meeting", webinar, {"registrants_total": total, "registrants_pending": pending},
                            update_modified=False)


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
