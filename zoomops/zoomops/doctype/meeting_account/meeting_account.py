from urllib.parse import quote

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_url

from zoomops.audit import write_audit

CREDENTIAL_FIELDS = ("zoom_account_id", "client_id", "client_secret", "webhook_secret_token", "enabled",
                     "google_domain", "google_admin_email")
GOOGLE = "Google Meet"


class MeetingAccount(Document):
    def validate(self):
        if self.platform == GOOGLE:
            self.validate_google()
        self.zoom_account_id = (self.zoom_account_id or "").strip()
        self.client_id = (self.client_id or "").strip()
        self.webhook_url = None if self.platform == GOOGLE else get_url(f"/api/method/zoomops.webhooks.receive?account={quote(self.name or self.account_name or '')}")
        if not self.enabled:
            self.auth_status = "Disabled"
        elif self.auth_status == "Disabled":
            self.auth_status = "Not Connected"
        users = [row.user for row in self.account_admins]
        if len(users) != len(set(users)):
            frappe.throw(_("The same user is listed twice in Account Admins."))

    def validate_google(self):
        import json

        from zoomops.google_meet import SCOPES

        self.google_domain = (self.google_domain or "").strip().lower().lstrip("@")
        self.google_admin_email = (self.google_admin_email or "").strip().lower()
        if self.google_admin_email and not self.google_admin_email.endswith("@" + self.google_domain):
            frappe.throw(_("Admin User Email must be in the domain {0}.").format(self.google_domain))
        self.google_scopes = ",".join(SCOPES)
        raw = (self.google_key_json or "").strip()
        if raw:
            try:
                key = json.loads(raw)
            except ValueError:
                frappe.throw(_("The service account key is not valid JSON. Paste the whole downloaded key file."))
            if key.get("type") != "service_account" or not key.get("private_key") or not key.get("client_email"):
                frappe.throw(_("This is not a service account key file (type service_account with a private key)."))
            self.google_client_email = key["client_email"]
            self.google_client_id = key.get("client_id")
            self.flags.google_key = json.dumps(key)
            self.google_key_json = ""  # never stored in plain text
            self.flags.google_key_changed = True
        elif not self.is_new() and not self.google_client_email:
            frappe.throw(_("Paste the service account key (JSON)."))
        elif self.is_new():
            frappe.throw(_("Paste the service account key (JSON)."))

    def on_update(self):
        if self.flags.google_key:
            from frappe.utils.password import set_encrypted_password

            set_encrypted_password(self.doctype, self.name, self.flags.google_key, "google_key_json")
            self.flags.google_key = None
        changed = [f for f in CREDENTIAL_FIELDS if self.has_value_changed(f)]
        if self.flags.google_key_changed:
            changed.append("google_key_json")
        if changed and not self.is_new():
            from zoomops.auth import invalidate_token
            from zoomops.google_meet import invalidate

            invalidate_token(self.name)
            invalidate(self.name)
            write_audit("Account Credentials Changed", "Meeting Account", self.name, self.name,
                        after={"fields": changed}, origin="Desk")
        if self.flags.in_insert:
            write_audit("Account Added", "Meeting Account", self.name, self.name,
                        after={"platform": self.platform, "zoom_account_id": self.zoom_account_id,
                               "google_domain": self.google_domain}, origin="Desk")

    def after_insert(self):
        self.flags.in_insert = True

    def on_trash(self):
        if frappe.db.exists("Online Meeting", {"zoom_account": self.name}):
            frappe.throw(_("This account has meetings. Disable it instead of deleting it."))
        write_audit("Account Deleted", "Meeting Account", self.name, self.name, origin="Desk")
