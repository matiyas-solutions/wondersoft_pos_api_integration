"""Whitelisted endpoints used by the Wondersoft Settings and Sync Log forms."""

import frappe
from frappe import _
from frappe.utils import add_days, getdate, today

from wondersoft_pos_api_integration.eshopaid import parse, sync
from wondersoft_pos_api_integration.eshopaid.client import EMPTY_RESULT_MARKERS, EshopaidAPIError, EshopaidClient

ALLOWED_ROLES = ("System Manager", "Accounts Manager")


def _check_access():
	if not set(ALLOWED_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def test_connection():
	_check_access()
	try:
		EshopaidClient().get_token(force_refresh=True)
	except EshopaidAPIError as e:
		frappe.throw(str(e), title=_("Connection failed"))
	return _("Connected. eShopaid issued an access token.")


MASTER_METHODS = ("PullStores", "PullPaymentModes", "PullCustomers", "PullSupplier")


def _master_records(response):
	"""Master methods wrap records differently from transactions:
	``Data.Store``, ``MasterPayments.PaymentModeLink``, ``Customers.Customer``."""
	for key, value in response.items():
		if key in ("Result", "Continue", "FailureReason", "WsTransaction") or not isinstance(value, dict):
			continue
		for inner in value.values():
			if isinstance(inner, list | dict):
				return parse.as_list(inner)
	return []


@frappe.whitelist()
def test_master_api(method, store_code=None, from_date=None, to_date=None):
	"""Call one eShopaid master method and summarise the answer. Reads only, posts nothing."""
	_check_access()
	if method not in MASTER_METHODS:
		frappe.throw(_("Unknown method {0}").format(method))

	from_date, to_date = getdate(from_date or add_days(today(), -30)), getdate(to_date or today())
	headers = {"HEADER_PAGENO": "1"}
	if method != "PullStores":
		headers |= {"HEADER_FROMDATE": from_date.strftime("%Y%m%d"), "HEADER_TODATE": to_date.strftime("%Y%m%d")}
	# PullSupplier returns "No Data Found" when a store code is sent, so only customers take it
	if method == "PullCustomers" and store_code:
		headers["HEADER_STORECODE"] = store_code

	client = EshopaidClient()
	try:
		body = client.process(method, headers)
		reason = str((body.get("Response") or {}).get("FailureReason") or "")
		if reason.startswith("HTTP 401"):
			body = client.process(method, headers, force_refresh=True)  # rule out an expired token
	except EshopaidAPIError as e:
		return {"method": method, "ok": False, "message": str(e)}

	response = body.get("Response") or {}
	if response.get("Result") != "SUCCESS":
		reason = str(response.get("FailureReason") or body)
		if reason.startswith("HTTP 401"):
			reason = _("HTTP 401: this method is not enabled for the eShopaid user")
		elif any(marker in reason.lower() for marker in EMPTY_RESULT_MARKERS):
			return {"method": method, "ok": True, "message": _("Working, but no records for this filter ({0})").format(reason)}
		return {"method": method, "ok": False, "message": reason[:500]}

	docs = parse.documents(body) or _master_records(response)
	page_count, _page_no, _nodes = parse.page_summary(body)
	return {
		"method": method,
		"ok": True,
		"message": _("{0} record(s) on page 1, {1} page(s)").format(len(docs), page_count or 1),
		"fields": sorted(docs[0].keys()) if docs and isinstance(docs[0], dict) else [],
		# the master response layout is not documented: show the raw answer when no records were found
		"sample": frappe.as_json(docs[0] if docs else body)[:1500],
	}


@frappe.whitelist()
def sync_now(from_date=None, to_date=None, kinds=None):
	_check_access()
	if isinstance(kinds, str):
		kinds = frappe.parse_json(kinds)
	sync.enqueue_sync(kinds=kinds or None, from_date=from_date or None, to_date=to_date or None)
	return _("Sync queued. Progress is recorded in Wondersoft Sync Log.")


@frappe.whitelist()
def retry(log_name):
	_check_access()
	result = sync.retry_log(log_name)
	return frappe.db.get_value(sync.LOG_DOCTYPE, log_name, ["status", "error"], as_dict=True) | {
		"result": result
	}
