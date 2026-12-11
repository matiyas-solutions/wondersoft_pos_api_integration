"""Customer and supplier master sync from eShopaid (PullCustomers, PullSupplier).

The match key is the eShopaid code: CustomerCode (the same code PullSales sends)
and SupplierCode. Customers are pulled per store as a created-or-modified delta;
suppliers come as the full list, and only when no store code is sent.

By default only customers already in ERPNext are updated, and credit customers
(AllowCredit = 1) are added, so retail walk-in customers don't flood ERPNext.
Credit limits are not copied: ERPNext would then block credit bills over the limit.
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, today

from wondersoft_pos_api_integration.eshopaid import parse
from wondersoft_pos_api_integration.eshopaid.client import EMPTY_RESULT_MARKERS, EshopaidAPIError
from wondersoft_pos_api_integration.eshopaid.posting import CUSTOMER_CODE_FIELD, SUPPLIER_CODE_FIELD

FIRST_CUSTOMER_PULL = "2000-01-01"  # first run: every customer ever created or modified
MAX_PAGES = 200


def records(response):
	"""Master records sit one level down: Data.Store, Customers.Customer, Suppliers.Supplier, ..."""
	for key, value in response.items():
		if key in ("Result", "Continue", "FailureReason", "WsTransaction") or not isinstance(value, dict):
			continue
		for inner in value.values():
			if isinstance(inner, list | dict):
				return parse.as_list(inner)
	return []


def pull_all(client, method, headers):
	"""Every record of a master method. Wondersoft sends no PageSummary here, so read pages
	until one is empty or repeats the previous page."""
	seen_first, out = None, []
	for page_no in range(1, MAX_PAGES + 1):
		body = client.process(method, {**headers, "HEADER_PAGENO": str(page_no)})
		response = body.get("Response") or {}
		if response.get("Result") != "SUCCESS":
			reason = str(response.get("FailureReason") or body)
			if any(marker in reason.lower() for marker in EMPTY_RESULT_MARKERS):
				break
			raise EshopaidAPIError(_("{0} failed: {1}").format(method, reason))
		page = records(response)
		if not page or page[0] == seen_first:  # the server ignored the page number
			break
		seen_first = page[0]
		out.extend(page)
	return out


def sync_suppliers(settings, client):
	counts = {"created": 0, "updated": 0, "unchanged": 0, "failed": 0}
	done = set()  # the same supplier comes once per store
	for record in pull_all(client, "PullSupplier", {}):
		code = _code("Supplier", record)
		if not code or code in done:
			continue
		done.add(code)
		_count(counts, _save_party(settings, "Supplier", record, create=True))
	return counts


def _code(doctype, record):
	# SupplierCode is empty on most UAT suppliers; WSSupplierCode is the code purchase bills carry
	if doctype == "Supplier":
		return parse.first(record, "SupplierCode", "WSSupplierCode")
	return parse.first(record, "CustomerCode")


def sync_customers(settings, client, from_date=None, to_date=None):
	start = getdate(from_date or add_days(settings.last_sync_customers or FIRST_CUSTOMER_PULL, -(settings.lookback_days or 0)))
	end = getdate(to_date or today())
	headers = {"HEADER_FROMDATE": start.strftime("%Y%m%d"), "HEADER_TODATE": end.strftime("%Y%m%d")}
	counts = {"created": 0, "updated": 0, "unchanged": 0, "ignored": 0, "failed": 0}
	done = set()  # a customer can come back from several stores
	for store in settings.store_mappings:
		for record in pull_all(client, "PullCustomers", {**headers, "HEADER_STORECODE": store.store_code}):
			code = _code("Customer", record)
			if not code or code in done:
				continue
			done.add(code)
			create = bool(settings.sync_all_customers) or parse.to_bool(record.get("AllowCredit"))
			_count(counts, _save_party(settings, "Customer", record, create=create))
	if not from_date:
		frappe.db.set_single_value("Wondersoft Settings", "last_sync_customers", end)
	return counts


def _count(counts, result):
	counts[result] = counts.get(result, 0) + 1


def _values(doctype, record):
	if doctype == "Customer":
		return {
			"customer_name": parse.first(record, "CustomerName"),
			"tax_id": parse.first(record, "GSTIN", "TIN"),
			"disabled": 0 if parse.to_bool(record.get("IsActive", "1")) else 1,
		}, parse.first(record, "CAMobile"), parse.first(record, "CAEmail")
	return {
		"supplier_name": parse.first(record, "SupplierName"),
		"tax_id": parse.first(record, "GSTNumber"),
		"disabled": 0 if parse.to_bool(record.get("IsActive", "1")) else 1,
	}, parse.first(record, "SPMobile"), parse.first(record, "SPEmail")


def _save_party(settings, doctype, record, create):
	"""Create or update one customer/supplier. Returns created, updated, unchanged, ignored or failed."""
	code_field = CUSTOMER_CODE_FIELD if doctype == "Customer" else SUPPLIER_CODE_FIELD
	code = _code(doctype, record)
	if not code:
		return "ignored"
	values, mobile, email = _values(doctype, record)
	values = {k: v for k, v in values.items() if v not in (None, "")}  # never blank out ERPNext data

	frappe.db.savepoint("wondersoft_party")
	try:
		name = frappe.db.get_value(doctype, {code_field: code}, "name")
		if name:
			doc = frappe.get_doc(doctype, name)
			if all(doc.get(k) == v for k, v in values.items()):
				return "unchanged"
			doc.update(values)
			doc.save(ignore_permissions=True)
			result = "updated"
		elif create:
			group_field = "customer_group" if doctype == "Customer" else "supplier_group"
			group = settings.get(group_field)
			if not group:
				raise frappe.ValidationError(_("Set {0} in Wondersoft Settings").format(_(doctype + " Group")))
			doc = frappe.get_doc({
				"doctype": doctype,
				code_field: code,
				group_field: group,
				"mobile_no": mobile,  # ERPNext makes the primary contact from these
				"email_id": email,
				**({"customer_type": "Company"} if doctype == "Customer" else {}),
				**values,
			})
			doc.set(f"{doctype.lower()}_name", values.get(f"{doctype.lower()}_name") or code)
			doc.insert(ignore_permissions=True)
			result = "created"
		else:
			return "ignored"
	except Exception:
		frappe.db.rollback(save_point="wondersoft_party")
		frappe.log_error(title=f"Wondersoft sync: {doctype} {code}")
		return "failed"
	frappe.db.commit()
	return result
