frappe.listview_settings["Wondersoft Sync Log"] = {
	get_indicator(doc) {
		const colors = {
			Synced: "green",
			Failed: "red",
			Pending: "orange",
			Skipped: "gray",
			Cancelled: "darkgrey",
		};
		return [__(doc.status), colors[doc.status] || "gray", "status,=," + doc.status];
	},
};
