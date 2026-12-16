"""Names used before ZoomOps 2.0 (see patches/rename_to_neutral_names.py)."""

RENAMES = [  # longest first
    ("Zoom Meeting Instance", "Meeting Instance"),
    ("Zoom Participant Session", "Meeting Participant Session"),
    ("Zoom Account Admin", "Meeting Account Admin"),
    ("Zoom Webinar Registrant", "Webinar Registrant"),
    ("Zoom Webinar Panelist", "Webinar Panelist"),
    ("Zoom Webhook Event", "Meeting Webhook Event"),
    ("Zoom Sync Conflict", "Meeting Sync Conflict"),
    ("Zoom Usage Daily", "Meeting Usage Daily"),
    ("Zoom Audit Trail", "Meeting Audit Trail"),
    ("Zoom Recording", "Meeting Recording"),
    ("Zoom API Log", "Meeting API Log"),
    ("Zoom Account", "Meeting Account"),
    ("Zoom Meeting", "Online Meeting"),
    ("Zoom Host", "Meeting Host"),
]
OLD_NAME = {new: old for old, new in RENAMES}
