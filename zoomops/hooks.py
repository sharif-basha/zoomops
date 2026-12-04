app_name = "zoomops"
app_title = "ZoomOps"
app_publisher = "ZoomOps"
app_description = "Multi-account Zoom meeting management, attendance tracking and audit for Frappe"
app_email = "admin@example.com"
app_license = "MIT"
required_apps = ["frappe"]

# Installation
# ------------
before_install = "zoomops.install.before_install"
after_install = "zoomops.install.after_install"
after_migrate = "zoomops.install.after_migrate"

# Scheduled Tasks
# ---------------
scheduler_events = {
    "cron": {
        # poll every account for hosts and upcoming meetings (safety net for webhooks)
        "*/15 * * * *": ["zoomops.tasks.sync_all_accounts"],
        "*/5 * * * *": [
            "zoomops.tasks.retry_pending_meetings",
            "zoomops.tasks.finalize_ended_instances",
            "zoomops.tasks.requeue_stuck_webhooks",
        ],
        "15 1 * * *": ["zoomops.tasks.nightly_backfill"],
        "30 2 * * *": ["zoomops.tasks.daily_rollup"],
        "0 3 * * *": [
            "zoomops.tasks.cleanup_old_logs",
            "zoomops.tasks.verify_audit_chain",
        ],
    }
}

# Permissions
# -----------
permission_query_conditions = {
    "Zoom Meeting": "zoomops.permissions.meeting_query",
    "Zoom Meeting Instance": "zoomops.permissions.instance_query",
    "Zoom Participant Session": "zoomops.permissions.session_query",
    "Zoom Recording": "zoomops.permissions.recording_query",
    "Zoom Webinar": "zoomops.permissions.webinar_query",
    "Zoom Webinar Registrant": "zoomops.permissions.registrant_query",
}

has_permission = {
    "Zoom Meeting": "zoomops.permissions.meeting_has_permission",
    "Zoom Meeting Instance": "zoomops.permissions.instance_has_permission",
    "Zoom Participant Session": "zoomops.permissions.session_has_permission",
    "Zoom Webinar": "zoomops.permissions.webinar_has_permission",
    "Zoom Webinar Registrant": "zoomops.permissions.registrant_has_permission",
}
