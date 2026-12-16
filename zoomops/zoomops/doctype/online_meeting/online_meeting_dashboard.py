from frappe import _


def get_data():
    """Connections tab on the Online Meeting form."""
    return {
        "fieldname": "zoom_meeting",
        "non_standard_fieldnames": {
            "Webinar Registrant": "zoom_webinar",
            "Meeting Audit Trail": "reference_name",
        },
        "dynamic_links": {"reference_name": ["Online Meeting", "reference_doctype"]},
        "transactions": [
            {"label": _("Runs"), "items": ["Meeting Instance", "Meeting Recording"]},
            {"label": _("People"), "items": ["Meeting Participant Session", "Webinar Registrant"]},
            {"label": _("Sync and Audit"), "items": ["Meeting Sync Conflict", "Meeting Audit Trail"]},
        ],
    }
