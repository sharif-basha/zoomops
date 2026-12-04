frappe.views.calendar["Zoom Meeting"] = {
	field_map: {
		start: "start_time",
		end: "end_time",
		id: "name",
		title: "topic",
		color: "color",
	},
	filters: [
		{
			fieldtype: "Select",
			fieldname: "event_type",
			options: "\nMeeting\nWebinar",
			label: __("Type"),
		},
		{
			fieldtype: "Link",
			fieldname: "zoom_account",
			options: "Zoom Account",
			label: __("Zoom Account"),
		},
		{
			fieldtype: "Link",
			fieldname: "host",
			options: "Zoom Host",
			label: __("Host"),
		},
	],
	get_events_method: "frappe.desk.calendar.get_events",
};
