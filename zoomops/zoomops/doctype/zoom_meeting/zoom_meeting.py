import frappe
from frappe.model.document import Document

from zoomops.controllers import ZoomEventController


class ZoomMeeting(ZoomEventController, Document):
    pass


def on_doctype_update():
    frappe.db.add_index("Zoom Meeting", ["host", "start_time"])
    frappe.db.add_index("Zoom Meeting", ["zoom_account", "start_time"])
