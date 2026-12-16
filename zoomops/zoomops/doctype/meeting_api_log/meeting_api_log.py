import frappe
from frappe.model.document import Document
from frappe.utils import add_days, cint, getdate


class MeetingAPILog(Document):
    @staticmethod
    def clear_old_logs(days=None):
        days = cint(days or frappe.db.get_single_value("ZoomOps Settings", "api_log_retention_days") or 90)
        frappe.db.delete("Meeting API Log", {"creation": ["<", add_days(getdate(), -days)]})


def on_doctype_update():
    frappe.db.add_index("Meeting API Log", ["zoom_account", "creation"])
