frappe.ui.form.on("Meeting Account", {
	refresh(frm) {
		const colors = {
			Active: "green",
			"Not Connected": "gray",
			"Reauthorization Required": "red",
			Disabled: "darkgrey",
		};
		if (!frm.is_new()) {
			frm.page.set_indicator(__(frm.doc.auth_status), colors[frm.doc.auth_status] || "gray");

			frm.add_custom_button(__("Test Connection"), () => {
				frappe.call({
					method: "zoomops.api.test_connection",
					args: { account: frm.doc.name },
					freeze: true,
					freeze_message: frm.doc.platform === "Google Meet" ? __("Contacting Google…") : __("Contacting Zoom…"),
					callback(r) {
						if (r.message) {
							const warnings = r.message.warnings || [];
							let message = frm.doc.platform === "Google Meet"
								? __("Connected to Google Workspace. {0} users synced. Tick <b>Manage This User's Meetings</b> on the Meeting Hosts whose Meet meetings ZoomOps should manage.", [r.message.hosts])
								: __("Connected to Zoom. {0} users synced, {1} licensed hosts.", [
									r.message.hosts,
									r.message.licensed_hosts || 0,
								]);
							if (warnings.length) {
								message += "<br><br><b>" + __("But:") + "</b><ul>" +
									warnings.map((w) => `<li>${frappe.utils.escape_html(w)}</li>`).join("") + "</ul>";
							}
							frappe.msgprint({
								title: warnings.length ? __("Connected, with problems") : __("Connected"),
								indicator: warnings.length ? "orange" : "green",
								message,
							});
							frm.reload_doc();
						}
					},
				});
			});

			frm.add_custom_button(
				__("Sync Now"),
				() => {
					frappe.call({
						method: "zoomops.api.sync_account_now",
						args: { account: frm.doc.name },
						callback: () =>
							frappe.show_alert({ message: __("Sync queued"), indicator: "green" }),
					});
				},
				__("Actions")
			);

			frm.add_custom_button(
				__("Import Past Meetings…"),
				() => {
					const d = new frappe.ui.Dialog({
						title: __("Import past meetings from Zoom"),
						fields: [
							{
								fieldname: "days",
								label: __("How far back"),
								fieldtype: "Select",
								options: [
									{ label: __("Last 30 days"), value: "30" },
									{ label: __("Last 90 days"), value: "90" },
									{ label: __("Last 180 days (maximum)"), value: "180" },
								],
								default: "90",
							},
							{
								fieldtype: "HTML",
								options: `<p class="text-muted small">${__("Imports meetings that already happened, with their actual start, end and attendee count. Attendee lists follow within minutes for paid Zoom plans. Runs in the background; the result appears in Last Sync Result.")}</p>`,
							},
						],
						primary_action_label: __("Import"),
						primary_action: (values) => {
							frappe.call({
								method: "zoomops.api.import_history_now",
								args: { account: frm.doc.name, days: values.days },
								callback: () => {
									d.hide();
									frappe.show_alert({ message: __("History import queued"), indicator: "green" });
								},
							});
						},
					});
					d.show();
				},
				__("Actions")
			);

			frm.add_custom_button(
				__("Import Recordings…"),
				() => {
					const d = new frappe.ui.Dialog({
						title: __("Import cloud recordings from Zoom"),
						fields: [
							{
								fieldname: "days",
								label: __("How far back"),
								fieldtype: "Select",
								options: [
									{ label: __("Last 30 days"), value: "30" },
									{ label: __("Last 90 days"), value: "90" },
									{ label: __("Last 180 days"), value: "180" },
									{ label: __("Last 365 days"), value: "365" },
								],
								default: "90",
							},
							{
								fieldtype: "HTML",
								options: `<p class="text-muted small">${__("Imports the cloud recordings every host of this account still has in Zoom (not the trash), linked to their meetings and runs. New recordings are also picked up by every 15-minute sync. Runs in the background; the result appears in Last Sync Result.")}</p>`,
							},
						],
						primary_action_label: __("Import"),
						primary_action: (values) => {
							frappe.call({
								method: "zoomops.api.import_recordings_now",
								args: { account: frm.doc.name, days: values.days },
								callback: () => {
									d.hide();
									frappe.show_alert({ message: __("Recordings import queued"), indicator: "green" });
								},
							});
						},
					});
					d.show();
				},
				__("Actions")
			);

			frm.add_custom_button(
				__("Backfill Past Meetings (7 days)"),
				() => {
					frappe.call({
						method: "zoomops.api.backfill_account_now",
						args: { account: frm.doc.name, days: 7 },
						callback: () =>
							frappe.show_alert({ message: __("Backfill queued"), indicator: "green" }),
					});
				},
				__("Actions")
			);

			if (frm.doc.platform !== "Google Meet") {
				frm.add_custom_button(
					__("Copy Webhook URL"),
					() => frappe.utils.copy_to_clipboard(frm.doc.webhook_url),
					__("Actions")
				);
			} else {
				frm.add_custom_button(
					__("Managed Users"),
					() => frappe.set_route("List", "Meeting Host", { zoom_account: frm.doc.name, manage_meetings: 1 }),
					__("View")
				);
			}

			frm.add_custom_button(
				__("Meetings"),
				() => frappe.set_route("List", "Online Meeting", { zoom_account: frm.doc.name }),
				__("View")
			);
			frm.add_custom_button(
				__("Hosts"),
				() => frappe.set_route("List", "Meeting Host", { zoom_account: frm.doc.name }),
				__("View")
			);
			frm.add_custom_button(
				__("API Log"),
				() => frappe.set_route("List", "Meeting API Log", { zoom_account: frm.doc.name }),
				__("View")
			);
		}

		if (frm.doc.auth_status === "Reauthorization Required" && frm.doc.last_error) {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${frappe.utils.escape_html(frm.doc.last_error)}</div>`
			);
		}
	},
});
