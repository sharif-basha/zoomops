import frappe

ROLES = ["ZoomOps Admin", "ZoomOps Manager", "ZoomOps User", "ZoomOps Auditor"]


def create_roles():
    for role in ROLES:
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)


def set_default_settings():
    settings = frappe.get_single("ZoomOps Settings")
    defaults = {
        "enable_auto_merge": 1,
        "finalize_delay_minutes": 15,
        "backfill_days": 2,
        "api_log_retention_days": 90,
        "webhook_event_retention_days": 30,
    }
    changed = False
    for key, value in defaults.items():
        if not settings.get(key):
            settings.set(key, value)
            changed = True
    if changed:
        settings.flags.ignore_permissions = True
        settings.save()


def add_indexes():
    frappe.db.add_index("Zoom Meeting", ["host", "start_time"])
    frappe.db.add_index("Zoom Meeting", ["zoom_account", "start_time"])
    frappe.db.add_index("Zoom Meeting Instance", ["zoom_account", "actual_start"])
    frappe.db.add_index("Zoom Participant Session", ["meeting_instance", "join_time"])
    frappe.db.add_index("Zoom Webhook Event", ["status", "received_at"])
    frappe.db.add_index("Zoom API Log", ["zoom_account", "creation"])
    frappe.db.add_index("Zoom Webinar", ["host", "start_time"])
    frappe.db.add_index("Zoom Meeting Instance", ["zoom_webinar"])
    frappe.db.add_index("Zoom Webinar Registrant", ["zoom_webinar", "status"])


def before_install():
    create_roles()


def after_install():
    create_roles()
    set_default_settings()
    add_indexes()
    from zoomops.setup_desk import setup_desk

    setup_desk()
    frappe.db.commit()


def after_migrate():
    create_roles()
    add_indexes()
    from zoomops.setup_desk import setup_desk

    setup_desk()
