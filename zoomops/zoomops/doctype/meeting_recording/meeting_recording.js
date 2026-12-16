frappe.ui.form.on("Meeting Recording", {
	refresh(frm) {
		const doc = frm.doc;
		frm.set_intro("");
		const saved = doc.archive_status === "Saved";
		const url = (download) =>
			`/api/method/zoomops.archive.stream?name=${encodeURIComponent(doc.name)}${download ? "&download=1" : ""}`;

		if (saved) {
			frm.add_custom_button(__("Play from NAS"), () => window.open(url(false), "_blank"));
			frm.add_custom_button(__("Download from NAS"), () => window.open(url(true), "_blank"));
			const ft = (doc.file_type || "").toUpperCase();
			const media = ft === "MP4" ? "video" : ft === "M4A" ? "audio" : null;
			if (media) {
				frm.set_intro(
					`<${media} controls preload="metadata" style="width:100%;max-height:420px" src="${url(false)}"></${media}>`
				);
			}
		} else if (doc.play_url) {
			// Zoom's link only until the NAS copy is saved
			frm.add_custom_button(__("Open in Zoom"), () => window.open(doc.play_url, "_blank"));
		}
		if (["Failed", "Pending"].includes(doc.archive_status) && frm.perm[0] && frm.perm[0].write) {
			frm.add_custom_button(__("Retry Copy to NAS"), () =>
				frappe.call({
					method: "zoomops.archive.retry",
					args: { name: doc.name },
					callback: () => {
						frappe.show_alert({ message: __("Download queued"), indicator: "green" });
						frm.reload_doc();
					},
				})
			);
		}
		zoomops_render_locations(frm);
	},
});

function zoomops_render_locations(frm) {
	const field = frm.get_field("nas_locations");
	if (!field) return;
	const $w = $(field.wrapper).empty();
	if (frm.is_new()) return;
	if (frm.doc.archive_status !== "Saved") {
		const why = {
			Pending: __("Waiting to be copied to the NAS."),
			Downloading: __("Being copied to the NAS now."),
			Failed: __("Copy to the NAS failed; see Last Download Error."),
			"Not Selected": __("Not copied to the NAS (file type not selected, or Zoom offers no download)."),
			Removed: __("The NAS copy was removed by the retention setting."),
		}[frm.doc.archive_status] || __("Not stored on the NAS.");
		$w.html(`<div class="text-muted small" style="margin-bottom:8px">${why}${
			frm.doc.play_url ? " " + __("Zoom's own link is shown under Zoom Cloud Links meanwhile.") : ""
		}</div>`);
		return;
	}
	frappe.call({
		method: "zoomops.archive.locations",
		args: { name: frm.doc.name },
		callback: (r) => {
			const loc = r.message || {};
			if (!loc.saved) return;
			const esc = frappe.utils.escape_html;
			const rows = [];
			const row = (label, value, opts = {}) => {
				if (!value) return;
				const shown = opts.link
					? `<a href="${esc(value)}" target="_blank" rel="noopener">${esc(opts.text || value)}</a>`
					: `<code style="white-space:pre-wrap;word-break:break-all">${esc(value)}</code>`;
				rows.push(`<tr>
					<td class="text-muted" style="width:170px;vertical-align:top;padding:6px 8px">${label}</td>
					<td style="padding:6px 8px">${shown}</td>
					<td style="width:70px;vertical-align:top;padding:6px 8px;text-align:right">
						<button class="btn btn-xs btn-default zoomops-copy" data-value="${esc(value)}">${__("Copy")}</button>
					</td></tr>`);
			};
			row(__("Play (browser)"), loc.play, { link: true, text: __("Open player") });
			row(__("Download (browser)"), loc.download, { link: true, text: __("Download file") });
			row(__("Windows network path"), loc.windows);
			row(__("Windows folder"), loc.windows_folder);
			row(__("NAS folder path"), loc.nas);
			row(__("File Station"), loc.file_station, { link: true, text: __("Open folder in File Station") });
			let note = `<div class="text-muted small" style="margin-top:6px">${__(
				"Browser links need a Frappe login and permission to this recording; plays and downloads are audited."
			)}`;
			if (loc.windows || loc.nas || loc.file_station) {
				note += " " + __(
					"Windows paths and File Station need your own NAS login with access to the zoom-recordings folder; access there is not audited by ZoomOps. Paste a Windows path into File Explorer (browsers cannot open it)."
				);
			} else if (loc.stored_as) {
				note += " " + __("Set the NAS locations in ZoomOps Settings to show Windows and File Station paths.");
			}
			note += "</div>";
			$w.html(`<table class="table table-bordered" style="margin-bottom:0;font-size:12px">${rows.join("")}</table>${note}`);
			$w.find(".zoomops-copy").on("click", function () {
				frappe.utils.copy_to_clipboard($(this).attr("data-value"));
			});
		},
	});
}
