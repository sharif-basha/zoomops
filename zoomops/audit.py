"""Append-only, hash-chained audit trail."""
import json

import frappe
from frappe.utils import now_datetime

from zoomops.legacy import OLD_NAME
from zoomops.utils import canonical_json, get_lock, redact, sha256

GENESIS = "GENESIS"


def compute_diff(before, after):
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []
    changes = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            changes.append({"field": key, "from": before.get(key), "to": after.get(key)})
    return changes


def _hash_payload(record):
    keys = ("action", "reference_doctype", "reference_name", "zoom_account", "actor", "origin",
            "event_time", "correlation_id", "before", "after", "diff")
    return canonical_json({k: (str(record.get(k)) if record.get(k) is not None else "") for k in keys})


def write_audit(action, reference_doctype=None, reference_name=None, zoom_account=None,
                before=None, after=None, origin="Desk", correlation_id=None):
    try:
        before_r = redact(before) if before is not None else None
        after_r = redact(after) if after is not None else None
        record = {
            "doctype": "Meeting Audit Trail",
            "action": action,
            "reference_doctype": reference_doctype,
            "reference_name": reference_name,
            "zoom_account": zoom_account,
            "actor": getattr(frappe.session, "user", None) or "Administrator",
            "origin": origin if origin in ("Desk", "API", "Webhook", "Scheduler", "System") else "System",
            "event_time": now_datetime().replace(microsecond=0),
            "ip_address": getattr(frappe.local, "request_ip", None),
            "correlation_id": correlation_id,
            "before": json.dumps(before_r, indent=1, default=str) if before_r is not None else None,
            "after": json.dumps(after_r, indent=1, default=str) if after_r is not None else None,
            "diff": json.dumps(compute_diff(before_r, after_r), indent=1, default=str) if before_r is not None and after_r is not None else None,
        }
        lock = get_lock("audit", timeout=15, blocking_timeout=15)
        acquired = lock.acquire()
        try:
            last = frappe.db.sql("select record_hash from `tabMeeting Audit Trail` order by name desc limit 1")
            record["prev_hash"] = last[0][0] if last and last[0][0] else GENESIS
            record["record_hash"] = sha256(record["prev_hash"] + _hash_payload(record))
            frappe.get_doc(record).insert(ignore_permissions=True)
        finally:
            if acquired:
                try:
                    lock.release()
                except Exception:
                    pass
    except Exception:
        frappe.log_error(title="ZoomOps: could not write audit record")


def verify_chain():
    """Recompute every record hash and check each prev_hash points at an existing record."""
    rows = frappe.db.sql(
        """select name, action, reference_doctype, reference_name, zoom_account, actor, origin,
                  event_time, correlation_id, `before`, `after`, diff, prev_hash, record_hash
           from `tabMeeting Audit Trail` order by name asc""",
        as_dict=True,
    )
    seen = {GENESIS}
    tampered, broken = [], []
    for r in rows:
        r["event_time"] = r["event_time"].replace(microsecond=0) if r.get("event_time") else None
        expected = sha256((r.prev_hash or "") + _hash_payload(r))
        if expected != r.record_hash and r.reference_doctype in OLD_NAME:
            # written before 2.0: the rename updated reference_doctype, the hash has the old name
            expected = sha256((r.prev_hash or "") + _hash_payload({**r, "reference_doctype": OLD_NAME[r.reference_doctype]}))
        if expected != r.record_hash:
            tampered.append(r.name)
        if r.prev_hash not in seen:
            broken.append(r.name)
        seen.add(r.record_hash)
    return {"records": len(rows), "tampered": tampered[:50], "broken_links": broken[:50]}
