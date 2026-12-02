"""Whitelisted endpoints used by the Wondersoft Settings and Sync Log forms."""

import frappe
from frappe import _

from wondersoft_pos_api_integration.eshopaid import sync
from wondersoft_pos_api_integration.eshopaid.client import EshopaidAPIError, EshopaidClient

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
