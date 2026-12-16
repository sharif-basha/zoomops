import frappe
from frappe import _
from frappe.model.document import Document

from zoomops.controllers import ZoomEventController
from zoomops.webinars import panelists_signature


class OnlineMeeting(ZoomEventController, Document):
    def validate_kind(self):
        if self.event_type == "Webinar":
            if self.meeting_type == "Instant":
                frappe.throw(_("Webinars cannot be Instant. Choose Scheduled or a recurring schedule."))
            emails = [(row.email or "").strip().lower() for row in self.panelists if row.email]
            if len(emails) != len(set(emails)):
                frappe.throw(_("The same panelist email is listed twice."))
            if self.is_new() and not frappe.db.get_value("Meeting Host", self.host, "webinar_licence"):
                frappe.msgprint(
                    _("Host {0} is not marked as having a Zoom Webinars licence. If Zoom rejects the webinar, "
                      "assign the add-on to this host in Zoom or choose another host.").format(self.host),
                    indicator="orange",
                    alert=True,
                )
        else:
            # webinar-only data never applies to meetings
            if self.panelists:
                self.set("panelists", [])
            self.approval_type = "No Registration"
        if not self.is_new() and self.has_value_changed("event_type") and self.zoom_meeting_id:
            frappe.throw(_("A session already created in Zoom cannot change between Meeting and Webinar."))

    def extra_changed(self):
        if self.event_type != "Webinar":
            return False
        return panelists_signature(self) != (self.panelists_snapshot or panelists_signature(frappe._dict(panelists=[])))


def on_doctype_update():
    frappe.db.add_index("Online Meeting", ["host", "start_time"])
    frappe.db.add_index("Online Meeting", ["zoom_account", "start_time"])
    frappe.db.add_index("Online Meeting", ["event_type", "zoom_meeting_id"])
