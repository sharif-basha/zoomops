import frappe
from frappe.model.document import Document


class MeetingParticipantSession(Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Meeting Participant Session", ["meeting_instance", "join_time"])
