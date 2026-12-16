from frappe import _


def get_data():
    """Connections tab on the Meeting Instance form."""
    return {
        "fieldname": "meeting_instance",
        "transactions": [
            {"label": _("This run"), "items": ["Meeting Participant Session", "Meeting Recording"]},
        ],
    }
