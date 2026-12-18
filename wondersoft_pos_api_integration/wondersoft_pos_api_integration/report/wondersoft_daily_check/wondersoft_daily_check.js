// Copyright (c) 2026, Matiyas Solutions LLP and contributors
// For license information, please see license.txt

frappe.query_reports["Wondersoft Daily Check"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -1),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -1),
			reqd: 1,
		},
		{ fieldname: "store_code", label: __("Store Code"), fieldtype: "Data" },
		{
			fieldname: "document_type",
			label: __("Document Type"),
			fieldtype: "Select",
			options: "\nSales\nSales Return\nPurchase\nPurchase Return",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		// highlight any row that does not match
		const bad = data && (Math.abs(data.difference || 0) >= 0.001 || data.not_posted > 0);
		return bad && ["difference", "not_posted"].includes(column.fieldname)
			? `<span style="color: var(--red-600); font-weight: 600">${value}</span>`
			: value;
	},
};
