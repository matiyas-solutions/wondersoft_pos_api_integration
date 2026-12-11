"""eShopaid vs ERPNext totals per day, store and document type.

The eShopaid side is every document pulled (its total as eShopaid sent it), the
ERPNext side is the submitted invoices those documents became. A difference means
a bill failed, is still pending, or its invoice was cancelled or changed by hand.
Cancelled and skipped bills are left out of both sides, as in the eShopaid day-end.
"""

import frappe
from frappe import _
from frappe.utils import add_days, today


def execute(filters=None):
	filters = frappe._dict(filters or {})
	conditions, values = ["log.posting_date between %(from_date)s and %(to_date)s"], {
		"from_date": filters.from_date or add_days(today(), -1),
		"to_date": filters.to_date or add_days(today(), -1),
	}
	if filters.store_code:
		conditions.append("log.store_code = %(store_code)s")
		values["store_code"] = filters.store_code
	if filters.document_type:
		conditions.append("log.document_type = %(document_type)s")
		values["document_type"] = filters.document_type

	# Returns carry opposite signs in eShopaid and ERPNext, so compare amounts without sign.
	data = frappe.db.sql(
		f"""
		select
			log.posting_date, log.store_code, log.document_type,
			count(*) as eshopaid_docs,
			sum(abs(log.eshopaid_total)) as eshopaid_total,
			sum(coalesce(si.name, pi.name) is not null) as erpnext_docs,
			sum(abs(coalesce(si.grand_total, pi.grand_total, 0))) as erpnext_total,
			sum(log.status in ('Failed', 'Pending')) as not_posted
		from `tabWondersoft Sync Log` log
		left join `tabSales Invoice` si
			on log.reference_doctype = 'Sales Invoice' and si.name = log.reference_name and si.docstatus = 1
		left join `tabPurchase Invoice` pi
			on log.reference_doctype = 'Purchase Invoice' and pi.name = log.reference_name and pi.docstatus = 1
		where log.status not in ('Cancelled', 'Skipped') and {" and ".join(conditions)}
		group by log.posting_date, log.store_code, log.document_type
		order by log.posting_date, log.store_code, log.document_type
		""",
		values,
		as_dict=True,
	)
	for row in data:
		row.difference = round((row.eshopaid_total or 0) - (row.erpnext_total or 0), 3)
	return columns(), data


def columns():
	return [
		{"label": _("Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": _("Store"), "fieldname": "store_code", "fieldtype": "Data", "width": 80},
		{"label": _("Document Type"), "fieldname": "document_type", "fieldtype": "Data", "width": 130},
		{"label": _("eShopaid Docs"), "fieldname": "eshopaid_docs", "fieldtype": "Int", "width": 110},
		{"label": _("eShopaid Total"), "fieldname": "eshopaid_total", "fieldtype": "Float", "precision": 3, "width": 130},
		{"label": _("ERPNext Docs"), "fieldname": "erpnext_docs", "fieldtype": "Int", "width": 110},
		{"label": _("ERPNext Total"), "fieldname": "erpnext_total", "fieldtype": "Float", "precision": 3, "width": 130},
		{"label": _("Difference"), "fieldname": "difference", "fieldtype": "Float", "precision": 3, "width": 110},
		{"label": _("Not Posted"), "fieldname": "not_posted", "fieldtype": "Int", "width": 100},
	]
