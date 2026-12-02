// Copyright (c) 2026, Matiyas Solutions LLP and contributors
// For license information, please see license.txt

const WS_API = "wondersoft_pos_api_integration.eshopaid.api";

frappe.ui.form.on("Wondersoft Settings", {
	setup(frm) {
		const company_filter = () => ({ filters: { company: frm.doc.company, is_group: 0 } });
		["sales_vat_account", "purchase_vat_account", "round_off_account", "default_cost_center"].forEach(
			(field) => frm.set_query(field, company_filter)
		);
		frm.set_query("cost_center", "store_mappings", company_filter);
		["sales_item", "purchase_item"].forEach((field) =>
			frm.set_query(field, () => ({ filters: { is_stock_item: 0, disabled: 0 } }))
		);
	},

	refresh(frm) {
		frm.add_custom_button(__("Test Connection"), () => {
			frappe.call({
				method: `${WS_API}.test_connection`,
				freeze: true,
				callback: (r) => r.message && frappe.msgprint(r.message),
			});
		});

		frm.add_custom_button(__("Sync Now"), () => {
			frappe.call({
				method: `${WS_API}.sync_now`,
				callback: (r) => r.message && frappe.show_alert({ message: r.message, indicator: "green" }),
			});
		});

		frm.add_custom_button(__("Sync Date Range"), () => {
			const dialog = new frappe.ui.Dialog({
				title: __("Sync a date range"),
				fields: [
					{ fieldname: "from_date", fieldtype: "Date", label: __("From Date"), reqd: 1 },
					{ fieldname: "to_date", fieldtype: "Date", label: __("To Date"), reqd: 1 },
					{
						fieldname: "kinds",
						fieldtype: "MultiSelect",
						label: __("Documents"),
						options: "Sales\nSales Return\nPurchase\nPurchase Return\nCancelled Sales",
						description: __("Leave empty for all"),
					},
				],
				primary_action_label: __("Sync"),
				primary_action(values) {
					const kinds = (values.kinds || "")
						.split(",")
						.map((k) => k.trim())
						.filter(Boolean);
					frappe.call({
						method: `${WS_API}.sync_now`,
						args: { from_date: values.from_date, to_date: values.to_date, kinds },
						callback: (r) =>
							r.message && frappe.show_alert({ message: r.message, indicator: "green" }),
					});
					dialog.hide();
				},
			});
			dialog.show();
		});
	},
});
