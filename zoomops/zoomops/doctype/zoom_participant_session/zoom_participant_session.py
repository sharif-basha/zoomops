import frappe
from frappe.model.document import Document


class ZoomParticipantSession(Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Zoom Participant Session", ["meeting_instance", "join_time"])
