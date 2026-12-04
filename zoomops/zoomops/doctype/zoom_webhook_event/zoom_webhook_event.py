import frappe
from frappe.model.document import Document


class ZoomWebhookEvent(Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Zoom Webhook Event", ["status", "received_at"])
