// Copyright (c) 2026, Matiyas Solutions LLP and contributors
// For license information, please see license.txt

const WS_API = "wondersoft_pos_api_integration.eshopaid.api";

function show_master_results(results) {
	const rows = results
		.map((r) => {
			const badge = r.ok
				? `<span class="indicator-pill green">${__("OK")}</span>`
				: `<span class="indicator-pill red">${__("Failed")}</span>`;
			const fields = (r.fields || []).length
				? `<div class="text-muted small">${__("Fields")}: ${frappe.utils.escape_html(r.fields.join(", "))}</div>`
				: "";
			const sample = r.sample
				? `<details><summary class="small">${__("Sample")}</summary><pre class="small">${frappe.utils.escape_html(
						r.sample
				  )}</pre></details>`
				: "";
			return `<tr><td><b>${r.method}</b></td><td>${badge}</td>
				<td>${frappe.utils.escape_html(r.message || "")}${fields}${sample}</td></tr>`;
		})
		.join("");
	frappe.msgprint({
		title: __("Master API test"),
		wide: true,
		message: `<table class="table table-bordered"><thead><tr><th>${__("Method")}</th><th>${__(
			"Status"
		)}</th><th>${__("Result")}</th></tr></thead><tbody>${rows}</tbody></table>`,
	});
}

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

		frm.add_custom_button(__("Test Master APIs"), () => {
			const dialog = new frappe.ui.Dialog({
				title: __("Test eShopaid master APIs"),
				fields: [
					{
						fieldname: "store_code",
						fieldtype: "Data",
						label: __("Store Code"),
						default: "WH",
						description: __("Used for customers"),
					},
					{
						fieldname: "from_date",
						fieldtype: "Date",
						label: __("From Date"),
						default: frappe.datetime.add_days(frappe.datetime.get_today(), -30),
					},
					{
						fieldname: "to_date",
						fieldtype: "Date",
						label: __("To Date"),
						default: frappe.datetime.get_today(),
					},
				],
				primary_action_label: __("Test"),
				async primary_action(values) {
					dialog.hide();
					const methods = ["PullStores", "PullPaymentModes", "PullCustomers", "PullSupplier"];
					const results = [];
					// one request per method, so a slow eShopaid answer can't time out the whole test
					for (const [i, method] of methods.entries()) {
						frappe.show_progress(__("Testing master APIs"), i, methods.length, method);
						let r;
						try {
							r = await frappe.call({
								method: `${WS_API}.test_master_api`,
								args: { method, ...values },
							});
						} catch (e) {
							r = null;
						}
						results.push(
							(r && r.message) || { method, ok: false, message: __("Server error, see Error Log") }
						);
					}
					frappe.hide_progress();
					show_master_results(results);
				},
			});
			dialog.show();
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
						options: "Customers\nSuppliers\nSales\nSales Return\nPurchase\nPurchase Return\nCancelled Sales",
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
