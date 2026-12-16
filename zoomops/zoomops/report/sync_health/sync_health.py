import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime


def execute(filters=None):
    columns = [
        {"label": _("Meeting Account"), "fieldname": "name", "fieldtype": "Link", "options": "Meeting Account", "width": 160},
        {"label": _("Enabled"), "fieldname": "enabled", "fieldtype": "Check", "width": 80},
        {"label": _("Connection"), "fieldname": "auth_status", "fieldtype": "Data", "width": 170},
        {"label": _("Last Sync"), "fieldname": "last_sync", "fieldtype": "Datetime", "width": 160},
        {"label": _("Last Sync Result"), "fieldname": "last_sync_status", "fieldtype": "Data", "width": 260},
        {"label": _("Pending"), "fieldname": "pending", "fieldtype": "Int", "width": 80},
        {"label": _("Failed"), "fieldname": "failed", "fieldtype": "Int", "width": 80},
        {"label": _("Open Conflicts"), "fieldname": "conflicts", "fieldtype": "Int", "width": 110},
        {"label": _("Last Webhook"), "fieldname": "last_webhook", "fieldtype": "Datetime", "width": 160},
        {"label": _("Webhook Failures (24h)"), "fieldname": "webhook_failed", "fieldtype": "Int", "width": 160},
        {"label": _("API Errors (24h)"), "fieldname": "api_errors", "fieldtype": "Int", "width": 120},
        {"label": _("Rate Limited (24h)"), "fieldname": "rate_limited", "fieldtype": "Int", "width": 130},
    ]
    since = add_to_date(now_datetime(), hours=-24)
    accounts = frappe.get_list(
        "Meeting Account",
        fields=["name", "enabled", "auth_status", "last_sync", "last_sync_status"],
        order_by="name asc",
    )
    for a in accounts:
        a.pending = sum(frappe.db.count(dt, {"zoom_account": a.name, "sync_status": "Pending"}) for dt in ("Online Meeting",))
        a.failed = sum(frappe.db.count(dt, {"zoom_account": a.name, "sync_status": "Failed"}) for dt in ("Online Meeting",))
        a.conflicts = frappe.db.count("Meeting Sync Conflict", {"zoom_account": a.name, "status": "Open"})
        last = frappe.db.sql("select max(received_at) from `tabMeeting Webhook Event` where zoom_account = %s", a.name)
        a.last_webhook = last[0][0] if last else None
        a.webhook_failed = frappe.db.count("Meeting Webhook Event", {"zoom_account": a.name, "status": "Failed", "received_at": [">", since]})
        a.api_errors = frappe.db.count("Meeting API Log", {"zoom_account": a.name, "status_code": [">=", 400], "creation": [">", since]})
        a.rate_limited = frappe.db.count("Meeting API Log", {"zoom_account": a.name, "status_code": 429, "creation": [">", since]})
    return columns, accounts
