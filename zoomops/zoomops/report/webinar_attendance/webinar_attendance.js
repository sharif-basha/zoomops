frappe.query_reports["Webinar Attendance"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -3),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{ fieldname: "zoom_account", label: __("Meeting Account"), fieldtype: "Link", options: "Meeting Account" },
		{
			fieldname: "zoom_meeting",
			label: __("Webinar"),
			fieldtype: "Link",
			options: "Online Meeting",
			get_query: () => ({ filters: { event_type: "Webinar" } }),
		},
	],
};
