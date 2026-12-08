import frappe


def execute():
    """Fill topic, type and host on recordings stored before those fields existed."""
    for r in frappe.get_all("Zoom Recording", filters={"topic": ["is", "not set"]},
                            fields=["name", "meeting_instance", "zoom_meeting"]):
        src = None
        if r.meeting_instance:
            src = frappe.db.get_value("Zoom Meeting Instance", r.meeting_instance, ["topic", "event_type", "host"], as_dict=True)
        if not src and r.zoom_meeting:
            src = frappe.db.get_value("Zoom Meeting", r.zoom_meeting, ["topic", "event_type", "host"], as_dict=True)
        if src:
            frappe.db.set_value("Zoom Recording", r.name, {"topic": src.topic, "event_type": src.event_type or "Meeting",
                                                           "host": src.host}, update_modified=False)
