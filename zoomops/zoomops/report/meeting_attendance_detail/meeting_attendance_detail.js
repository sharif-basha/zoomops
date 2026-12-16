frappe.query_reports["Meeting Attendance Detail"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "zoom_account",
			label: __("Meeting Account"),
			fieldtype: "Link",
			options: "Meeting Account",
		},
		{
			fieldname: "meeting_instance",
			label: __("Meeting Instance"),
			fieldtype: "Link",
			options: "Meeting Instance",
		},
		{
			fieldname: "zoom_meeting",
			label: __("Online Meeting"),
			fieldtype: "Link",
			options: "Online Meeting",
		},
		{
			fieldname: "external_only",
			label: __("External Participants Only"),
			fieldtype: "Check",
		},
	],
};
