from frappe import _


def get_data():
    """Connections tab on the Zoom Meeting form."""
    return {
        "fieldname": "zoom_meeting",
        "non_standard_fieldnames": {
            "Zoom Webinar Registrant": "zoom_webinar",
            "Zoom Audit Trail": "reference_name",
        },
        "dynamic_links": {"reference_name": ["Zoom Meeting", "reference_doctype"]},
        "transactions": [
            {"label": _("Runs"), "items": ["Zoom Meeting Instance", "Zoom Recording"]},
            {"label": _("People"), "items": ["Zoom Participant Session", "Zoom Webinar Registrant"]},
            {"label": _("Sync and Audit"), "items": ["Zoom Sync Conflict", "Zoom Audit Trail"]},
        ],
    }
