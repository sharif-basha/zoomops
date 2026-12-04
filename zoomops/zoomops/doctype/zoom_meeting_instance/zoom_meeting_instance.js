frappe.ui.form.on("Zoom Meeting Instance", {
	refresh(frm) {
		const colors = { Live: "green", Ended: "orange", Finalized: "blue" };
		frm.page.set_indicator(__(frm.doc.status), colors[frm.doc.status] || "gray");

		frm.add_custom_button(__("Participants"), () =>
			frappe.set_route("List", "Zoom Participant Session", { meeting_instance: frm.doc.name })
		);
		if (frm.doc.status !== "Live") {
			frm.add_custom_button(__("Re-pull Attendance from Zoom"), () => {
				frappe.call({
					method: "zoomops.api.refinalize_instance",
					args: { instance: frm.doc.name },
					callback: () =>
						frappe.show_alert({ message: __("Attendance refresh queued"), indicator: "green" }),
				});
			});
		}
		zoomops_render_insights(frm);
	},
});

function zoomops_render_insights(frm) {
	const wrapper = frm.get_field("insights_html").$wrapper;
	wrapper.html(`<div class="text-muted">${__("Loading insights…")}</div>`);
	frappe.call({
		method: "zoomops.api.get_meeting_insights",
		args: { instance: frm.doc.name },
		callback(r) {
			const data = r.message;
			if (!data) return;
			const esc = frappe.utils.escape_html;
			const rows = data.attendees
				.map(
					(a) => `<tr>
						<td>${esc(a.name)}${a.internal ? ` <span class="indicator-pill blue">${__("Internal")}</span>` : ""}</td>
						<td>${esc(a.email)}</td>
						<td>${esc(frappe.datetime.str_to_user(a.first_join))}</td>
						<td>${esc(frappe.datetime.str_to_user(a.last_leave))}</td>
						<td class="text-right">${a.minutes}</td>
						<td class="text-right">${a.percent}%</td>
						<td class="text-right">${a.sessions}</td>
					</tr>`
				)
				.join("");
			wrapper.html(`
				<div class="zoomops-chart"></div>
				<h5 class="mt-4">${__("Attendees")} (${data.attendees.length})</h5>
				<div class="table-responsive"><table class="table table-sm table-bordered">
					<thead><tr>
						<th>${__("Name")}</th><th>${__("Email")}</th><th>${__("First Joined")}</th>
						<th>${__("Last Left")}</th><th class="text-right">${__("Minutes")}</th>
						<th class="text-right">${__("Attended")}</th><th class="text-right">${__("Sessions")}</th>
					</tr></thead>
					<tbody>${rows || `<tr><td colspan="7" class="text-muted">${__("No participant data yet")}</td></tr>`}</tbody>
				</table></div>`);
			if (data.timeline.labels.length > 1) {
				new frappe.Chart(wrapper.find(".zoomops-chart")[0], {
					title: __("Participants in the meeting over time"),
					type: "line",
					height: 220,
					colors: ["#2D8CFF"],
					data: {
						labels: data.timeline.labels,
						datasets: [{ name: __("Participants"), values: data.timeline.values }],
					},
					lineOptions: { regionFill: 1, hideDots: 1 },
					axisOptions: { xIsSeries: 1, xAxisMode: "tick" },
				});
			}
		},
	});
}
