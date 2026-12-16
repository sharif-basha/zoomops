import frappe
from frappe.model.document import Document


class MeetingInstance(Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Meeting Instance", ["zoom_account", "actual_start"])
