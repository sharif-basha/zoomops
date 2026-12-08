from frappe import _


def get_data():
    """Connections tab on the Zoom Meeting Instance form."""
    return {
        "fieldname": "meeting_instance",
        "transactions": [
            {"label": _("This run"), "items": ["Zoom Participant Session", "Zoom Recording"]},
        ],
    }
