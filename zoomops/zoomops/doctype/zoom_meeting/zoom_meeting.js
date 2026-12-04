const ZOOMOPS_SYNC_COLORS = {
	Pending: "orange",
	Synced: "green",
	Failed: "red",
	Conflict: "red",
	Deleted: "darkgrey",
	"Deleted Remotely": "darkgrey",
};

frappe.ui.form.on("Zoom Meeting", {
	setup(frm) {
		frm.set_query("host", () => ({
			filters: { zoom_account: frm.doc.zoom_account || "" },
		}));
	},

	refresh(frm) {
		if (!frm.is_new()) {
			frm.page.set_indicator(
				__(frm.doc.sync_status),
				ZOOMOPS_SYNC_COLORS[frm.doc.sync_status] || "gray"
			);
		}
		const tz = (frappe.boot.time_zone && (frappe.boot.time_zone.user || frappe.boot.time_zone.system)) || frappe.boot.sysdefaults.time_zone;
		if (tz) {
			frm.set_df_property("start_time", "description", __("Enter the time in {0}. Zoom receives the same moment in time.", [`<b>${tz}</b>`]));
		}
		zoomops_meeting.add_buttons(frm);
		zoomops_meeting.show_alerts(frm);
		zoomops_meeting.poll_while_pending(frm);

		// Only lock cancelled meetings. Note: frm.set_read_only() takes no argument
		// and always makes the form read-only, so call it only when needed.
		const locked = ["Deleted", "Deleted Remotely"].includes(frm.doc.sync_status);
		if (locked) {
			frm.set_read_only();
			frm.disable_save();
		}
	},

	zoom_account(frm) {
		frm.set_value("host", null);
		if (!frm.doc.zoom_account) return;
		frappe.db
			.get_list("Zoom Host", {
				filters: { zoom_account: frm.doc.zoom_account, user_type: "Licensed" },
				fields: ["name"],
				limit: 2,
			})
			.then((hosts) => {
				if (hosts.length === 1) frm.set_value("host", hosts[0].name);
			});
	},
});

const zoomops_meeting = {
	add_buttons(frm) {
		const doc = frm.doc;
		const deleted = ["Deleted", "Deleted Remotely"].includes(doc.sync_status);

		if (frm.is_new() || !doc.zoom_meeting_id) {
			frm.add_custom_button(__("Find Free Account"), () => this.find_free_account(frm));
		}
		if (frm.is_new()) return;

		if (doc.zoom_meeting_id && !deleted) {
			frm.add_custom_button(__("Start Meeting"), () => {
				frappe.call({
					method: "zoomops.api.get_start_url",
					args: { meeting: doc.name },
					callback(r) {
						if (r.message) window.open(r.message, "_blank");
					},
				});
			}).addClass("btn-primary");

			frm.add_custom_button(
				__("Copy Join Link"),
				() => frappe.utils.copy_to_clipboard(doc.join_url),
				__("Actions")
			);
			frm.add_custom_button(
				__("Copy Invitation"),
				() => {
					frappe.call({
						method: "zoomops.api.get_invitation",
						args: { meeting: doc.name },
						callback(r) {
							if (r.message) frappe.utils.copy_to_clipboard(r.message);
						},
					});
				},
				__("Actions")
			);
		}

		if (!deleted) {
			frm.add_custom_button(
				__("Sync Now"),
				() => {
					frappe.call({
						method: "zoomops.api.sync_meeting_now",
						args: { meeting: doc.name },
						callback() {
							frappe.show_alert({ message: __("Sync queued"), indicator: "green" });
							setTimeout(() => frm.reload_doc(), 3000);
						},
					});
				},
				__("Actions")
			);
			frm.add_custom_button(
				__("Cancel in Zoom"),
				() => {
					frappe.confirm(
						__("Cancel this meeting in Zoom? Attendees will no longer be able to join."),
						() => {
							frappe.call({
								method: "zoomops.api.cancel_meeting",
								args: { meeting: doc.name },
								callback() {
									frappe.show_alert({ message: __("Cancellation queued"), indicator: "orange" });
									setTimeout(() => frm.reload_doc(), 3000);
								},
							});
						}
					);
				},
				__("Actions")
			);
		}

		if (doc.sync_status === "Conflict") {
			frm.add_custom_button(__("Resolve Conflict"), () => {
				frappe.db
					.get_value("Zoom Sync Conflict", { zoom_meeting: doc.name, status: "Open" }, "name")
					.then((r) => {
						if (r.message && r.message.name) frappe.set_route("Form", "Zoom Sync Conflict", r.message.name);
					});
			}).addClass("btn-danger");
		}

		frm.add_custom_button(
			__("Instances & Attendance"),
			() => frappe.set_route("List", "Zoom Meeting Instance", { zoom_meeting: doc.name }),
			__("View")
		);
		frm.add_custom_button(
			__("Audit Trail"),
			() =>
				frappe.set_route("List", "Zoom Audit Trail", {
					reference_doctype: "Zoom Meeting",
					reference_name: doc.name,
				}),
			__("View")
		);
	},

	show_alerts(frm) {
		const doc = frm.doc;
		if (doc.sync_status === "Failed" && doc.sync_error) {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${__("Zoom rejected the last change")}: ${frappe.utils.escape_html(doc.sync_error)}</div>`
			);
		} else if (doc.sync_status === "Conflict") {
			frm.dashboard.set_headline_alert(
				`<div class="text-danger">${__("This meeting was changed in both Desk and Zoom. Resolve the conflict to continue syncing.")}</div>`
			);
		} else if (doc.sync_status === "Pending" && !frm.is_new()) {
			frm.dashboard.set_headline_alert(
				`<div class="text-warning">${__("Sending changes to Zoom…")}${doc.sync_error ? " " + frappe.utils.escape_html(doc.sync_error) : ""}</div>`
			);
		} else if (doc.join_url) {
			frm.dashboard.set_headline_alert(
				`${__("Join link")}: <a href="${encodeURI(doc.join_url)}" target="_blank" rel="noopener">${frappe.utils.escape_html(doc.join_url)}</a>`
			);
		}
	},

	poll_while_pending(frm) {
		if (frm.is_new() || frm.doc.sync_status !== "Pending") return;
		frm.__zoomops_polls = (frm.__zoomops_polls || 0) + 1;
		if (frm.__zoomops_polls > 6) return;
		setTimeout(() => {
			if (!frm.is_dirty() && frm.doc.sync_status === "Pending") frm.reload_doc();
		}, 4000);
	},

	find_free_account(frm) {
		if (!frm.doc.start_time) {
			frappe.msgprint(__("Set the Start Time and Duration first."));
			return;
		}
		frappe.call({
			method: "zoomops.api.get_availability",
			args: {
				start_time: frm.doc.start_time,
				duration: frm.doc.duration || 60,
				exclude: frm.is_new() ? "" : frm.doc.name,
			},
			callback(r) {
				const rows = r.message || [];
				if (!rows.length) {
					frappe.msgprint(__("No licensed hosts found. Run Test Connection on your Zoom accounts first."));
					return;
				}
				const d = new frappe.ui.Dialog({
					title: __("Free accounts for this time"),
					size: "large",
					fields: [{ fieldtype: "HTML", fieldname: "list" }],
				});
				const html = rows
					.map((row, i) => {
						const status = row.busy
							? `<span class="indicator-pill red">${__("Busy")}: ${frappe.utils.escape_html(row.clash || "")}</span>`
							: `<span class="indicator-pill green">${__("Free")}</span>`;
						const btn = row.busy
							? ""
							: `<button class="btn btn-xs btn-primary" data-idx="${i}">${__("Use")}</button>`;
						return `<tr><td>${frappe.utils.escape_html(row.account)}</td><td>${frappe.utils.escape_html(row.host_name || row.host)}</td><td>${status}</td><td class="text-right">${btn}</td></tr>`;
					})
					.join("");
				d.fields_dict.list.$wrapper.html(
					`<table class="table table-sm"><thead><tr><th>${__("Account")}</th><th>${__("Host")}</th><th>${__("Status")}</th><th></th></tr></thead><tbody>${html}</tbody></table>`
				);
				d.fields_dict.list.$wrapper.on("click", "button[data-idx]", async function () {
					const row = rows[$(this).data("idx")];
					await frm.set_value("zoom_account", row.account);
					await frm.set_value("host", row.host);
					d.hide();
				});
				d.show();
			},
		});
	},
};
