from urllib.parse import quote

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_url

from zoomops.audit import write_audit

CREDENTIAL_FIELDS = ("zoom_account_id", "client_id", "client_secret", "webhook_secret_token", "enabled")


class MeetingAccount(Document):
    def validate(self):
        self.zoom_account_id = (self.zoom_account_id or "").strip()
        self.client_id = (self.client_id or "").strip()
        self.webhook_url = get_url(f"/api/method/zoomops.webhooks.receive?account={quote(self.name or self.account_name or '')}")
        if not self.enabled:
            self.auth_status = "Disabled"
        elif self.auth_status == "Disabled":
            self.auth_status = "Not Connected"
        users = [row.user for row in self.account_admins]
        if len(users) != len(set(users)):
            frappe.throw(_("The same user is listed twice in Account Admins."))

    def on_update(self):
        changed = [f for f in CREDENTIAL_FIELDS if self.has_value_changed(f)]
        if changed and not self.is_new():
            from zoomops.auth import invalidate_token

            invalidate_token(self.name)
            write_audit("Account Credentials Changed", "Meeting Account", self.name, self.name,
                        after={"fields": changed}, origin="Desk")
        if self.flags.in_insert:
            write_audit("Account Added", "Meeting Account", self.name, self.name,
                        after={"zoom_account_id": self.zoom_account_id}, origin="Desk")

    def after_insert(self):
        self.flags.in_insert = True

    def on_trash(self):
        if frappe.db.exists("Online Meeting", {"zoom_account": self.name}):
            frappe.throw(_("This account has meetings. Disable it instead of deleting it."))
        write_audit("Account Deleted", "Meeting Account", self.name, self.name, origin="Desk")
