import frappe
from frappe.model.document import Document


class ZoomMeetingInstance(Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Zoom Meeting Instance", ["zoom_account", "actual_start"])
