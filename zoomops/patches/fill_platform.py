"""ZoomOps 2.0: existing accounts are Zoom accounts; copy the platform onto their meetings and hosts."""
import frappe


def execute():
    frappe.db.sql("update `tabMeeting Account` set platform='Zoom' where ifnull(platform, '')=''")
    for table in ("tabOnline Meeting", "tabMeeting Host"):
        frappe.db.sql(f"""update `{table}` t join `tabMeeting Account` a on a.name = t.zoom_account
                          set t.platform = a.platform where ifnull(t.platform, '') = ''""")
