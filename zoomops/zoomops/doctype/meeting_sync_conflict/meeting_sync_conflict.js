frappe.ui.form.on("Meeting Sync Conflict", {
	refresh(frm) {
		frm.page.set_indicator(__(frm.doc.status), frm.doc.status === "Open" ? "red" : "green");
		render_conflict_diff(frm);
		if (frm.doc.status !== "Open") return;
		const resolve = (resolution) => {
			frappe.confirm(
				resolution === "Keep Local"
					? __("Overwrite Zoom with the Desk version of this meeting?")
					: __("Overwrite the Desk record with the Zoom version of this meeting?"),
				() =>
					frappe.call({
						method: "zoomops.api.resolve_conflict",
						args: { conflict: frm.doc.name, resolution },
						freeze: true,
						callback: () => frm.reload_doc(),
					})
			);
		};
		frm.add_custom_button(__("Keep Desk Version"), () => resolve("Keep Local")).addClass("btn-primary");
		frm.add_custom_button(__("Keep Zoom Version"), () => resolve("Keep Remote"));
	},
});

function render_conflict_diff(frm) {
	const parse = (v) => {
		try {
			return JSON.parse(v || "{}");
		} catch (e) {
			return {};
		}
	};
	const local = parse(frm.doc.local_snapshot);
	const remote = parse(frm.doc.remote_snapshot);
	const base = parse(frm.doc.base_snapshot);
	const conflicting = (frm.doc.conflicting_fields || "").split(",").map((s) => s.trim());
	const show = (v) => frappe.utils.escape_html(typeof v === "object" ? JSON.stringify(v) : String(v ?? ""));
	const keys = [...new Set([...Object.keys(local), ...Object.keys(remote)])].filter(
		(k) => JSON.stringify(local[k]) !== JSON.stringify(remote[k]) || conflicting.includes(k)
	);
	const rows = keys
		.map(
			(k) => `<tr class="${conflicting.includes(k) ? "table-danger" : ""}">
				<td><b>${frappe.utils.escape_html(k)}</b></td>
				<td>${show(base[k])}</td><td>${show(local[k])}</td><td>${show(remote[k])}</td></tr>`
		)
		.join("");
	frm.get_field("diff_html").$wrapper.html(`
		<table class="table table-sm table-bordered">
			<thead><tr><th>${__("Field")}</th><th>${__("Last synced")}</th><th>${__("Desk")}</th><th>${__("Zoom")}</th></tr></thead>
			<tbody>${rows || `<tr><td colspan="4">${__("No differences")}</td></tr>`}</tbody>
		</table>
		<p class="text-muted small">${__("Highlighted rows were changed on both sides.")}</p>`);
}
