frappe.listview_settings["Meeting Host"] = {
	add_fields: ["user_type"],
	get_indicator(doc) {
		return doc.user_type === "Licensed"
			? [__("Licensed"), "green", "user_type,=,Licensed"]
			: [__(doc.user_type || "Other"), "gray", `user_type,=,${doc.user_type}`];
	},
};
