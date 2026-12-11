"""Turn one eShopaid document into one submitted ERPNext invoice.

Every invoice uses a single generic non-stock item (qty 1, rate = base amount),
plus a VAT row and a rounding row as "Actual" charges, so the ERPNext grand total
always equals the eShopaid document total.

Sign handling: eShopaid sends sales-return amounts as negatives and purchase-return
amounts as positives. All amounts are first normalised to the document's own
direction (a positive grand total), then ERPNext's sign is applied once: qty -1
and negative charges/payments for returns.
"""

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import get_bank_cash_account
from frappe import _

from wondersoft_pos_api_integration.eshopaid import parse

KEY_FIELD = "wondersoft_doc_number"  # unique key (DocNumber); see parse.document_key
REF_KEY_FIELD = "wondersoft_ref_doc_number"
WSDN_FIELD = "wondersoft_wsdn"  # kept for reference only: not unique
REF_WSDN_FIELD = "wondersoft_ref_wsdn"
CUSTOMER_CODE_FIELD = "wondersoft_customer_code"
SUPPLIER_CODE_FIELD = "wondersoft_supplier_code"

TOTAL_TOLERANCE = 0.0015  # half of the smallest OMR unit (0.001), plus float noise


class PostingError(Exception):
	"""A data or configuration problem with one document; the sync log records it and moves on."""


# ----------------------------------------------------------------- lookups


def get_store(settings, record):
	keys = ("StoreCode", "AlternateStoreCode", "WSStoreCode", "OrderStoreCode", "OriginStoreCode")
	codes = [code for code in (parse.first(record, key) for key in keys) if code]
	by_code = {(row.store_code or "").strip().lower(): row for row in settings.store_mappings}
	for code in codes:
		if code.lower() in by_code:
			return by_code[code.lower()]
	raise PostingError(
		_("Store {0} is not mapped in Wondersoft Settings > Stores").format(" / ".join(codes) or "?")
	)


def get_payment_mapping(settings, payment):
	keys = [k for k in (parse.first(payment, "PaymentModeCode"), parse.first(payment, "PaymentMode")) if k]
	by_mode = {
		(row.eshopaid_payment_mode or "").strip().lower(): row for row in settings.payment_mode_mappings
	}
	for key in keys:
		if key.lower() in by_mode:
			return by_mode[key.lower()]
	raise PostingError(
		_("Payment mode {0} is not mapped in Wondersoft Settings > Payment Modes").format(
			" / ".join(keys) or "?"
		)
	)


def _find_party(doctype, code_field, codes):
	for code in codes:
		name = frappe.db.get_value(doctype, {code_field: code}, "name")
		if name:
			return name
	return None


def unique_party_name(doctype, name, code):
	"""Same name, different eShopaid code (e.g. two customers called RAJU): keep them apart, never merge."""
	return f"{name} ({code})" if frappe.db.exists(doctype, name) else name


def get_or_create_customer(settings, record):
	"""Customer for the bill's customer code, or None when the bill has no code."""
	codes = [c for c in (parse.first(record, "CustomerCode"), parse.first(record, "WSCustomerCode")) if c]
	if not codes:
		return None
	name = _find_party("Customer", CUSTOMER_CODE_FIELD, codes)
	if name:
		return name
	if not settings.create_missing_parties:
		raise PostingError(_("No Customer has eShopaid code {0}").format(codes[0]))
	customer = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": unique_party_name("Customer", parse.first(record, "CustomerName", "OrdCustomerName") or codes[0], codes[0]),
			"customer_type": "Company",
			"customer_group": _require(settings.customer_group, _("Customer Group")),
			CUSTOMER_CODE_FIELD: codes[0],
		}
	)
	customer.insert(ignore_permissions=True)
	return customer.name


def get_or_create_supplier(settings, record):
	codes = [c for c in (parse.first(record, "SupplierCode"), parse.first(record, "AlternateSupplierCode")) if c]
	if not codes:
		raise PostingError(_("Document has no supplier code"))
	name = _find_party("Supplier", SUPPLIER_CODE_FIELD, codes)
	if name:
		return name
	if not settings.create_missing_parties:
		raise PostingError(_("No Supplier has eShopaid code {0}").format(codes[0]))
	supplier = frappe.get_doc(
		{
			"doctype": "Supplier",
			"supplier_name": unique_party_name("Supplier", parse.first(record, "SupplierName") or codes[0], codes[0]),
			"supplier_group": _require(settings.supplier_group, _("Supplier Group")),
			SUPPLIER_CODE_FIELD: codes[0],
		}
	)
	supplier.insert(ignore_permissions=True)
	return supplier.name


def find_synced_invoice(doctype, key):
	if not key:
		return None
	return frappe.db.get_value(doctype, {KEY_FIELD: key, "docstatus": 1}, "name")


def _find_original(doctype, record):
	"""The submitted invoice a return points to, by RefDocNumber.

	Falls back to RefWSDN only when exactly one invoice has that WSDN, because a
	truncated WSDN can be shared by up to ten bills.
	"""
	original = find_synced_invoice(doctype, parse.reference_key(record))
	if original:
		return original
	ref_wsdn = parse.first(record, "RefWSDN")
	if ref_wsdn:
		matches = frappe.get_all(doctype, filters={WSDN_FIELD: ref_wsdn, "docstatus": 1}, pluck="name", limit=2)
		if len(matches) == 1:
			return matches[0]
	return None


def _set_keys(doc, record, is_return):
	doc.set(KEY_FIELD, parse.document_key(record))
	doc.set(WSDN_FIELD, record.get("WSDN"))
	if is_return:
		doc.set(REF_KEY_FIELD, parse.reference_key(record))
		doc.set(REF_WSDN_FIELD, parse.first(record, "RefWSDN", "OrderWSDN4SRagainstSale"))


def _return_against(doctype, record, party_field, party):
	"""Original invoice to link a return to, or None.

	Links only the first return against an original: every invoice carries qty 1
	of the generic item, so ERPNext would reject a second partial return. Later
	returns post as standalone credit/debit notes that still store the original's key.
	"""
	original = _find_original(doctype, record)
	if not original or frappe.db.get_value(doctype, original, party_field) != party:
		return None
	if frappe.db.exists(doctype, {"return_against": original, "docstatus": 1, "is_return": 1}):
		return None
	return original


# ------------------------------------------------------------------ helpers


def _require(value, label):
	if not value:
		raise PostingError(_("Set {0} in Wondersoft Settings").format(label))
	return value


def _normalise(totals):
	"""Flip all components so the grand total is positive (document direction)."""
	if totals["grand_total"] < 0:
		totals = {key: -value for key, value in totals.items()}
	if totals["base"] < 0:
		raise PostingError(
			_("Base amount is negative ({0}); check the totals in the payload").format(totals["base"])
		)
	return totals


def _description(record, kind):
	number = parse.first(record, "DocNumber2", "POSBillNo", "DocNumber", "InvoiceNumber") or ""
	return f"eShopaid {kind} {number} ({parse.document_key(record)})"


def _append_item_and_charges(doc, settings, item_code, vat_account, totals, sign, cost_center, purchase):
	doc.append(
		"items",
		{"item_code": item_code, "qty": sign, "rate": float(totals["base"]), "cost_center": cost_center},
	)
	charges = []
	if totals["tax"]:
		charges.append((_require(vat_account, _("VAT account")), "VAT", totals["tax"]))
	if totals["rounding"]:
		charges.append((_require(settings.round_off_account, _("Round Off Account")), "Rounding", totals["rounding"]))
	for account, description, amount in charges:
		row = {
			"charge_type": "Actual",
			"account_head": account,
			"description": description,
			"tax_amount": sign * float(amount),
			"cost_center": cost_center,
		}
		if purchase:
			row.update({"category": "Total", "add_deduct_tax": "Add"})
		doc.append("taxes", row)


def _check_total(doc, expected):
	if abs(float(doc.grand_total) - float(expected)) > TOTAL_TOLERANCE:
		raise PostingError(
			_("Grand total {0} does not match eShopaid total {1}").format(doc.grand_total, expected)
		)


# -------------------------------------------------------------------- sales


def _split_payments(settings, record):
	"""Return ({mode_of_payment: amount}, credit_amount), amounts in document direction.

	The sign of a payment row is not reliable in eShopaid: some sales returns send the
	refund as -14.900, others as +14.900 against the same negative TotalNet. A payment
	always runs in the document's direction, so only its size is used.
	"""
	paid, credit = {}, 0
	for payment in parse.as_list(record.get("Payments"), "Payment"):
		amount = abs(parse.to_decimal(payment.get("Amount")))
		if not amount:
			continue
		mapping = get_payment_mapping(settings, payment)
		if mapping.treatment == "Ignore":
			continue
		if mapping.treatment == "Credit":
			credit += amount
			continue
		mode = _require(mapping.mode_of_payment, _("Mode of Payment for {0}").format(mapping.eshopaid_payment_mode))
		paid[mode] = paid.get(mode, 0) + amount
	return {mode: amount for mode, amount in paid.items() if amount}, credit


def _sales_invoice(settings, record, is_return):
	store = get_store(settings, record)
	cost_center = store.cost_center or settings.default_cost_center
	totals = _normalise(parse.sales_totals(record))
	paid, credit = _split_payments(settings, record)
	b2b = (record.get("BusinessTransactionType") or "").strip().upper() == "B2B"

	# B2B bills and bills with a credit part go to the real customer; everything else to walk-in.
	customer = get_or_create_customer(settings, record) if (b2b or credit) else None
	if not customer:
		if b2b:
			raise PostingError(_("B2B bill has no customer code"))
		customer = store.walk_in_customer
		if not customer:
			raise PostingError(_("Store {0} has no walk-in customer").format(store.store_code))

	posting_date = parse.to_date(record.get("DocDate")) or parse.to_date(record.get("BillDate"))
	if not posting_date:
		raise PostingError(_("Document has no date"))

	sign = -1 if is_return else 1
	si = frappe.new_doc("Sales Invoice")
	si.flags.ignore_pos_profile = True  # never let a POS Profile override customer/taxes
	si.flags.dont_auto_add_taxes = True  # VAT comes from eShopaid, not from a template
	si.update(
		{
			"company": _require(settings.company, _("Company")),
			"customer": customer,
			"posting_date": posting_date,
			"set_posting_time": 1,
			"due_date": posting_date,
			"cost_center": cost_center,
			"disable_rounded_total": 1,
			"is_return": int(is_return),
			"is_pos": 1 if paid else 0,
			"remarks": _description(record, "sales return" if is_return else "bill"),
		}
	)
	_set_keys(si, record, is_return)
	posting_time = parse.to_time(record.get("DocTime") or record.get("BillTime"))
	if posting_time:
		si.posting_time = posting_time

	if is_return:
		si.return_against = _return_against("Sales Invoice", record, "customer", customer)

	_append_item_and_charges(
		si,
		settings,
		_require(settings.sales_item, _("Sales Item")),
		settings.sales_vat_account,
		totals,
		sign,
		cost_center,
		purchase=False,
	)
	for mode_of_payment, amount in paid.items():
		si.append(
			"payments",
			{
				"mode_of_payment": mode_of_payment,
				"amount": sign * float(amount),
				"account": get_bank_cash_account(mode_of_payment, si.company).get("account"),
			},
		)

	si.insert(ignore_permissions=True)
	_check_total(si, sign * totals["grand_total"])
	si.submit()
	return si


def post_sales(settings, record):
	return _sales_invoice(settings, record, is_return=False)


def post_sales_return(settings, record):
	return _sales_invoice(settings, record, is_return=True)


def cancel_sales(invoice_name):
	si = frappe.get_doc("Sales Invoice", invoice_name)
	if si.docstatus == 1:
		si.flags.ignore_permissions = True
		si.cancel()
	return si


# ----------------------------------------------------------------- purchase


def _purchase_invoice(settings, record, is_return):
	store = get_store(settings, record)
	cost_center = store.cost_center or settings.default_cost_center
	totals = _normalise(parse.purchase_totals(record))
	supplier = get_or_create_supplier(settings, record)

	posting_date = (parse.to_date(record.get("DocDate")) if is_return else None) or parse.to_date(
		record.get("GRNDate")
	)
	if not posting_date:
		raise PostingError(_("Document has no date"))

	sign = -1 if is_return else 1
	pi = frappe.new_doc("Purchase Invoice")
	pi.flags.dont_auto_add_taxes = True
	pi.update(
		{
			"company": _require(settings.company, _("Company")),
			"supplier": supplier,
			"posting_date": posting_date,
			"set_posting_time": 1,
			"due_date": posting_date,
			"cost_center": cost_center,
			"disable_rounded_total": 1,
			"is_return": int(is_return),
			"remarks": _description(record, "purchase return" if is_return else "GRN"),
		}
	)
	_set_keys(pi, record, is_return)
	if not is_return:
		pi.bill_no = parse.first(record, "InvoiceNumber")
		bill_date = parse.to_date(record.get("InvoiceDate"))
		if pi.bill_no and bill_date and bill_date <= posting_date:
			pi.bill_date = bill_date
	else:
		pi.return_against = _return_against("Purchase Invoice", record, "supplier", supplier)

	_append_item_and_charges(
		pi,
		settings,
		_require(settings.purchase_item, _("Purchase Item")),
		settings.purchase_vat_account,
		totals,
		sign,
		cost_center,
		purchase=True,
	)

	pi.insert(ignore_permissions=True)
	_check_total(pi, sign * totals["grand_total"])
	pi.submit()
	return pi


def post_purchase(settings, record):
	return _purchase_invoice(settings, record, is_return=False)


def post_purchase_return(settings, record):
	return _purchase_invoice(settings, record, is_return=True)
