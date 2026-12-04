import frappe
from frappe import _
from frappe.model.document import Document

from zoomops.controllers import ZoomEventController
from zoomops.webinars import panelists_signature


class ZoomWebinar(ZoomEventController, Document):
    def validate_kind(self):
        emails = [(row.email or "").strip().lower() for row in self.panelists if row.email]
        if len(emails) != len(set(emails)):
            frappe.throw(_("The same panelist email is listed twice."))
        host_licence = frappe.db.get_value("Zoom Host", self.host, "webinar_licence")
        if not host_licence and self.is_new():
            frappe.msgprint(
                _("Host {0} is not marked as having a Zoom Webinars licence. If Zoom rejects the webinar, "
                  "assign the add-on to this host in Zoom or choose another host.").format(self.host),
                indicator="orange",
                alert=True,
            )

    def extra_changed(self):
        return panelists_signature(self) != (self.panelists_snapshot or panelists_signature(frappe._dict(panelists=[])))


def on_doctype_update():
    frappe.db.add_index("Zoom Webinar", ["host", "start_time"])
    frappe.db.add_index("Zoom Webinar", ["zoom_account", "start_time"])
