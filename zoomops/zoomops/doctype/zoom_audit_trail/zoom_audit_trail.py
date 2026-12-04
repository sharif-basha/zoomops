import frappe
from frappe import _
from frappe.model.document import Document


class ZoomAuditTrail(Document):
    def on_update(self):
        if not self.flags.in_insert:
            frappe.throw(_("Audit records cannot be changed."))

    def on_trash(self):
        frappe.throw(_("Audit records cannot be deleted."))


def on_doctype_update():
    frappe.db.add_index("Zoom Audit Trail", ["reference_doctype", "reference_name"])
