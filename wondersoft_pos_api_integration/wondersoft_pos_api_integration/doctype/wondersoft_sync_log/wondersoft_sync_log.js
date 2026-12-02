// Copyright (c) 2026, Matiyas Solutions LLP and contributors
// For license information, please see license.txt

frappe.ui.form.on("Wondersoft Sync Log", {
	refresh(frm) {
		if (["Failed", "Pending"].includes(frm.doc.status)) {
			frm.add_custom_button(__("Retry"), () => {
				frappe.call({
					method: "wondersoft_pos_api_integration.eshopaid.api.retry",
					args: { log_name: frm.doc.name },
					freeze: true,
					freeze_message: __("Posting..."),
					callback: () => frm.reload_doc(),
				});
			});
		}
	},
});
