// The Live Board is now part of the Zoom Control Room; keep this address working for old links and bookmarks.
frappe.pages["zoom-live-board"].on_page_load = function () {
	frappe.set_route("zoom-control-room");
};
frappe.pages["zoom-live-board"].on_page_show = function () {
	frappe.set_route("zoom-control-room");
};
