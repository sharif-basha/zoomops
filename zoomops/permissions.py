"""Record-level access for users who only hold the ZoomOps User role.

Admins, Managers and Auditors see everything their role allows; Managers can be
narrowed further with standard User Permissions on Zoom Account.
"""
import frappe

UNRESTRICTED_ROLES = {"System Manager", "ZoomOps Admin", "ZoomOps Manager", "ZoomOps Auditor"}


def _is_restricted(user):
    user = user or frappe.session.user
    if user == "Administrator":
        return False
    roles = set(frappe.get_roles(user))
    return "ZoomOps User" in roles and not (roles & UNRESTRICTED_ROLES)


def _admin_accounts_sql(u):
    return f"(select parent from `tabZoom Account Admin` where user = {u} and parenttype = 'Zoom Account')"


def _meeting_names_sql(u):
    return f"""(select m.name from `tabZoom Meeting` m
        where m.owner = {u}
           or m.host in (select h.name from `tabZoom Host` h where h.frappe_user = {u})
           or m.zoom_account in {_admin_accounts_sql(u)})"""


def _webinar_names_sql(u):
    return f"""(select w.name from `tabZoom Webinar` w
        where w.owner = {u}
           or w.host in (select h.name from `tabZoom Host` h where h.frappe_user = {u})
           or w.zoom_account in {_admin_accounts_sql(u)})"""


def _own_event_condition(table, u):
    return f"""(`tab{table}`.owner = {u}
        or `tab{table}`.host in (select h.name from `tabZoom Host` h where h.frappe_user = {u})
        or `tab{table}`.zoom_account in {_admin_accounts_sql(u)})"""


def webinar_query(user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return ""
    return _own_event_condition("Zoom Webinar", frappe.db.escape(user))


def registrant_query(user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return ""
    u = frappe.db.escape(user)
    return f"(`tabZoom Webinar Registrant`.zoom_webinar in {_webinar_names_sql(u)})"


def meeting_query(user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return ""
    u = frappe.db.escape(user)
    return f"""(`tabZoom Meeting`.owner = {u}
        or `tabZoom Meeting`.host in (select h.name from `tabZoom Host` h where h.frappe_user = {u})
        or `tabZoom Meeting`.zoom_account in {_admin_accounts_sql(u)})"""


def instance_query(user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return ""
    u = frappe.db.escape(user)
    return f"""(`tabZoom Meeting Instance`.zoom_meeting in {_meeting_names_sql(u)}
        or `tabZoom Meeting Instance`.zoom_webinar in {_webinar_names_sql(u)}
        or `tabZoom Meeting Instance`.zoom_account in {_admin_accounts_sql(u)})"""


def session_query(user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return ""
    u = frappe.db.escape(user)
    return f"""(`tabZoom Participant Session`.frappe_user = {u}
        or `tabZoom Participant Session`.zoom_meeting in {_meeting_names_sql(u)}
        or `tabZoom Participant Session`.zoom_webinar in {_webinar_names_sql(u)}
        or `tabZoom Participant Session`.zoom_account in {_admin_accounts_sql(u)})"""


def recording_query(user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return ""
    u = frappe.db.escape(user)
    return f"""(`tabZoom Recording`.zoom_meeting in {_meeting_names_sql(u)}
        or `tabZoom Recording`.zoom_account in {_admin_accounts_sql(u)})"""


# ---------------------------------------------------------------------------
def _account_admin(account, user, need_write=False):
    filters = {"parent": account, "parenttype": "Zoom Account", "user": user}
    if need_write:
        filters["can_write_meetings"] = 1
    return bool(account and frappe.db.exists("Zoom Account Admin", filters))


def _can_access_meeting(meeting_name, user, ptype="read", doctype="Zoom Meeting"):
    if not meeting_name:
        return False
    m = frappe.db.get_value(doctype, meeting_name, ["owner", "host", "zoom_account"], as_dict=True)
    if not m:
        return False
    if m.owner == user:
        return True
    if m.host and frappe.db.get_value("Zoom Host", m.host, "frappe_user") == user:
        return True
    return _account_admin(m.zoom_account, user, need_write=ptype in ("write", "delete", "cancel"))


def meeting_has_permission(doc, ptype=None, user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user) or doc.is_new():
        return True
    if doc.owner == user:
        return True
    if doc.host and frappe.db.get_value("Zoom Host", doc.host, "frappe_user") == user:
        return True
    return _account_admin(doc.zoom_account, user, need_write=ptype in ("write", "delete", "cancel"))


def instance_has_permission(doc, ptype=None, user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return True
    return (_can_access_meeting(doc.zoom_meeting, user)
            or _can_access_meeting(doc.get("zoom_webinar"), user, doctype="Zoom Webinar")
            or _account_admin(doc.zoom_account, user))


def session_has_permission(doc, ptype=None, user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return True
    if doc.frappe_user == user:
        return True
    return (_can_access_meeting(doc.zoom_meeting, user)
            or _can_access_meeting(doc.get("zoom_webinar"), user, doctype="Zoom Webinar")
            or _account_admin(doc.zoom_account, user))


def registrant_has_permission(doc, ptype=None, user=None, **kwargs):
    user = user or frappe.session.user
    if not _is_restricted(user):
        return True
    return _can_access_meeting(doc.zoom_webinar, user, ptype, doctype="Zoom Webinar")


webinar_has_permission = meeting_has_permission
