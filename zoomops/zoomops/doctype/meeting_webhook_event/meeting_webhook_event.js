frappe.ui.form.on("Meeting Webhook Event", {
	refresh(frm) {
		if (["Failed", "Queued"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Retry"), () =>
				frappe.call({
					method: "zoomops.api.retry_webhook_event",
					args: { event: frm.doc.name },
					callback: () => frappe.show_alert({ message: __("Queued"), indicator: "green" }),
				})
			);
		}
	},
});
