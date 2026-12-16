"""Scheduler entry points (see hooks.scheduler_events)."""
import frappe
from frappe.utils import add_days, add_to_date, cint, getdate, now_datetime, today


def _enabled_accounts():
    return frappe.get_all(
        "Meeting Account",
        filters={"enabled": 1, "auth_status": ["in", ["Active", "Not Connected"]]},
        pluck="name",
    )


def sync_all_accounts():
    for account in _enabled_accounts():
        frappe.enqueue(
            "zoomops.sync.sync_account",
            queue="long",
            timeout=1500,
            account=account,
            job_id=f"zoomops-sync-{account}",
            deduplicate=True,
        )


def retry_pending_meetings():
    from zoomops.meetings import enqueue_push

    cutoff = add_to_date(now_datetime(), minutes=-2)
    for doctype in ("Online Meeting",):
        pending = frappe.get_all(
            doctype,
            filters={"sync_status": "Pending", "modified": ["<", cutoff]},
            fields=["name", "pending_action"],
            limit=200,
        )
        for m in pending:
            enqueue_push(m.name, action="delete" if m.pending_action == "Delete" else "sync", doctype=doctype)


def finalize_ended_instances():
    delay = cint(frappe.db.get_single_value("ZoomOps Settings", "finalize_delay_minutes") or 15)
    cutoff = add_to_date(now_datetime(), minutes=-delay)
    rows = frappe.get_all(
        "Meeting Instance",
        filters={"status": "Ended", "actual_end": ["<", cutoff], "finalize_attempts": ["<", 3]},
        pluck="name",
        limit=100,
    )
    for name in rows:
        frappe.enqueue("zoomops.analytics.finalize_instance", queue="long", timeout=900, instance_name=name,
                       job_id=f"zoomops-finalize-{name}", deduplicate=True)
    # meetings that never received meeting.ended (missed webhook): close after 24h
    stale = frappe.get_all(
        "Meeting Instance",
        filters={"status": "Live", "actual_start": ["<", add_to_date(now_datetime(), hours=-24)]},
        pluck="name",
        limit=100,
    )
    for name in stale:
        frappe.db.set_value("Meeting Instance", name, "status", "Ended")


def requeue_stuck_webhooks():
    cutoff = add_to_date(now_datetime(), minutes=-5)
    events = frappe.get_all(
        "Meeting Webhook Event",
        filters={"status": "Queued", "received_at": ["<", cutoff], "attempts": ["<", 5]},
        pluck="name",
        limit=500,
    )
    for name in events:
        frappe.enqueue("zoomops.webhooks.process_event", queue="short", event=name)


def nightly_backfill():
    for account in _enabled_accounts():
        frappe.enqueue("zoomops.sync.backfill_past_instances", queue="long", timeout=3000, account=account)


def daily_rollup():
    from zoomops.analytics import rollup_day

    for offset in (1, 2, 3):  # yesterday plus late-finalized days
        rollup_day(add_days(today(), -offset))
    rollup_day(today())


def cleanup_old_logs():
    settings = frappe.get_single("ZoomOps Settings")
    rules = [
        ("Meeting API Log", cint(settings.api_log_retention_days)),
        ("Meeting Webhook Event", cint(settings.webhook_event_retention_days)),
        ("Meeting Participant Session", cint(settings.participant_retention_days)),
    ]
    for doctype, days in rules:
        if days <= 0:
            continue
        cutoff = add_days(getdate(), -days)
        table = f"`tab{doctype}`"
        while True:  # in chunks, so a large backlog never locks the table for long
            frappe.db.sql(f"delete from {table} where creation < %s limit 5000", (cutoff,))
            frappe.db.commit()
            if not frappe.db.sql("select 1 from " + table + " where creation < %s limit 1", (cutoff,)):
                break
    frappe.db.commit()


def verify_audit_chain():
    from zoomops.audit import verify_chain

    result = verify_chain()
    ok = not result["tampered"] and not result["broken_links"]
    summary = (
        f"OK: {result['records']} records verified"
        if ok
        else f"PROBLEM: {len(result['tampered'])} altered, {len(result['broken_links'])} broken links. "
        f"Altered: {', '.join(map(str, result['tampered'][:10]))} Broken: {', '.join(map(str, result['broken_links'][:10]))}"
    )
    frappe.db.set_single_value("ZoomOps Settings", {"last_audit_verification": now_datetime(), "last_audit_verification_result": summary})
    if not ok:
        frappe.log_error(title="ZoomOps audit chain verification failed", message=summary)
    frappe.db.commit()
