frappe.ui.form.on("Zoom Recording", {
	refresh(frm) {
		const doc = frm.doc;
		frm.set_intro("");
		const url = (download) =>
			`/api/method/zoomops.archive.stream?name=${encodeURIComponent(doc.name)}${download ? "&download=1" : ""}`;
		if (doc.archive_status === "Saved") {
			frm.add_custom_button(__("Play from Storage"), () => window.open(url(false), "_blank"));
			frm.add_custom_button(__("Download from Storage"), () => window.open(url(true), "_blank"));
			const ft = (doc.file_type || "").toUpperCase();
			const media = ft === "MP4" ? "video" : ft === "M4A" ? "audio" : null;
			if (media) {
				frm.set_intro(
					`<${media} controls preload="metadata" style="width:100%;max-height:420px" src="${url(false)}"></${media}>`
				);
			}
		}
		if (["Failed", "Pending"].includes(doc.archive_status) && frm.perm[0] && frm.perm[0].write) {
			frm.add_custom_button(__("Retry Copy to Storage"), () =>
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
		if (doc.play_url) frm.add_custom_button(__("Open in Zoom"), () => window.open(doc.play_url, "_blank"));
	},
});
