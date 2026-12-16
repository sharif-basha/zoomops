import frappe
from frappe.model.document import Document


class MeetingWebhookEvent(Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Meeting Webhook Event", ["status", "received_at"])
