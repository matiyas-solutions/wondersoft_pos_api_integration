"""Pull documents from eShopaid and post them, one sync log row per document."""

import json
import traceback
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, getdate, now_datetime, today

from wondersoft_pos_api_integration.eshopaid import masters, parse, posting
from wondersoft_pos_api_integration.eshopaid.client import EshopaidAPIError, EshopaidClient
from wondersoft_pos_api_integration.wondersoft_pos_api_integration.doctype.wondersoft_sync_log.wondersoft_sync_log import (
	log_name,
)

LOG_DOCTYPE = "Wondersoft Sync Log"

# document_type -> how to pull it and how to post it
KINDS = {
	"Sales": {
		"method": "PullSales",
		"headers": {"HEADER_MODE": "Sales"},
		"setting": "sync_sales",
		"last_field": "last_sync_sales",
		"post": posting.post_sales,
		"target": "Sales Invoice",
	},
	"Sales Return": {
		"method": "PullSalesReturn",
		"headers": {},
		"setting": "sync_sales_returns",
		"last_field": "last_sync_sales_return",
		"post": posting.post_sales_return,
		"target": "Sales Invoice",
	},
	"Purchase": {
		"method": "PullPurchase",
		"headers": {},
		"setting": "sync_purchases",
		"last_field": "last_sync_purchase",
		"post": posting.post_purchase,
		"target": "Purchase Invoice",
	},
	"Purchase Return": {
		"method": "PullPurchaseReturn",
		"headers": {},
		"setting": "sync_purchase_returns",
		"last_field": "last_sync_purchase_return",
		"post": posting.post_purchase_return,
		"target": "Purchase Invoice",
	},
}

CANCELLED_SALES = {
	"method": "PullSales",
	"headers": {"HEADER_MODE": "CancelledSales"},
	"setting": "sync_cancelled_sales",
	"last_field": "last_sync_cancelled_sales",
}

# Masters run first, so bills find their customer and supplier already filled in.
MASTERS = {
	"Customers": {"setting": "sync_customers", "sync": masters.sync_customers},
	"Suppliers": {"setting": "sync_suppliers", "sync": lambda settings, client, *_: masters.sync_suppliers(settings, client)},
}

# Run order matters: originals before their returns, and sales before cancellations.
RUN_ORDER = ("Sales", "Purchase", "Sales Return", "Purchase Return")


# ---------------------------------------------------------------- entry points


def scheduled_sync():
	"""Hourly scheduler hook."""
	settings = frappe.get_cached_doc("Wondersoft Settings")
	if not settings.enabled:
		return
	enqueue_sync()


def enqueue_sync(kinds=None, from_date=None, to_date=None):
	frappe.enqueue(
		"wondersoft_pos_api_integration.eshopaid.sync.run_sync",
		queue="long",
		timeout=60 * 60,
		job_id="wondersoft_eshopaid_sync",
		deduplicate=True,
		kinds=kinds,
		from_date=from_date,
		to_date=to_date,
	)


def run_sync(kinds=None, from_date=None, to_date=None):
	settings = frappe.get_doc("Wondersoft Settings")
	client = EshopaidClient(settings)
	kinds = kinds or [*MASTERS, *RUN_ORDER, "Cancelled Sales"]
	summary = {}
	for kind in kinds:
		config = MASTERS.get(kind) or (CANCELLED_SALES if kind == "Cancelled Sales" else KINDS[kind])
		if not settings.get(config["setting"]):
			continue
		try:
			if kind in MASTERS:
				summary[kind] = config["sync"](settings, client, from_date, to_date)
			else:
				summary[kind] = _sync_kind(settings, client, kind, config, from_date, to_date)
		except EshopaidAPIError as e:
			# A connection or API problem stops this kind; the next run retries the same window.
			frappe.db.rollback()
			frappe.log_error(title=f"Wondersoft sync: {kind}", message=str(e))
			summary[kind] = {"error": str(e)}
	frappe.db.set_single_value("Wondersoft Settings", "last_sync_at", now_datetime())
	frappe.db.commit()
	return summary


# ------------------------------------------------------------------- windows


def _date_window(settings, config, from_date, to_date):
	end = getdate(to_date or today())
	if from_date:
		return getdate(from_date), end
	start_floor = getdate(settings.sync_start_date) if settings.sync_start_date else None
	last = settings.get(config["last_field"])
	if last:
		start = getdate(add_days(last, -(settings.lookback_days or 0)))
		if start_floor:
			start = max(start, start_floor)
	elif start_floor:
		start = start_floor
	else:
		frappe.throw(_("Set the Sync Start Date in Wondersoft Settings"))
	return start, end


def _chunks(start, end, days):
	days = max(int(days or 1), 1)
	cursor = start
	while cursor <= end:
		chunk_end = min(cursor + timedelta(days=days - 1), end)
		yield cursor, chunk_end
		cursor = chunk_end + timedelta(days=1)


def _sync_kind(settings, client, kind, config, from_date, to_date):
	start, end = _date_window(settings, config, from_date, to_date)
	counts = {"synced": 0, "failed": 0, "skipped": 0}
	for chunk_start, chunk_end in _chunks(start, end, settings.days_per_request):
		for record in client.iter_documents(config["method"], chunk_start, chunk_end, config["headers"]):
			if kind == "Cancelled Sales":
				result = process_cancellation(record)
			else:
				result = process_document(settings, kind, record)
			counts[result] = counts.get(result, 0) + 1
		# The window is advanced only when every page of the chunk was read.
		if not from_date:
			frappe.db.set_single_value("Wondersoft Settings", config["last_field"], chunk_end)
			settings.set(config["last_field"], chunk_end)
		frappe.db.commit()
	return counts


# ----------------------------------------------------------------- documents


def _get_log(kind, record):
	"""The log for this document, keyed by DocNumber (WSDN is not unique)."""
	key = parse.document_key(record)
	if not key:
		return None
	name = log_name(kind, key)
	if frappe.db.exists(LOG_DOCTYPE, name):
		return frappe.get_doc(LOG_DOCTYPE, name)
	log = frappe.new_doc(LOG_DOCTYPE)
	log.update({"document_key": key, "document_type": kind, "status": "Pending"})
	return log


def _fill_log(log, record):
	log.wsdn = parse.first(record, "WSDN")
	log.store_code = parse.first(record, "StoreCode", "AlternateStoreCode", "WSStoreCode")
	log.party_code = parse.first(record, "CustomerCode", "SupplierCode", "AlternateSupplierCode")
	log.document_number = parse.first(record, "DocNumber2", "DocNumber", "InvoiceNumber")
	log.posting_date = parse.to_date(record.get("DocDate") or record.get("GRNDate"))
	totals = (
		parse.purchase_totals(record) if log.document_type.startswith("Purchase") else parse.sales_totals(record)
	)
	log.eshopaid_total = float(totals["grand_total"])
	log.payload = json.dumps(record, indent=1, ensure_ascii=False)


def process_document(settings, kind, record, force=False):
	"""Post one document. Returns "synced", "failed" or "skipped"."""
	log = _get_log(kind, record)
	if log is None:
		frappe.log_error(title=f"Wondersoft sync: {kind} without DocNumber", message=json.dumps(record)[:5000])
		return "failed"
	if not force and log.status in ("Synced", "Skipped", "Cancelled"):
		return "skipped"

	_fill_log(log, record)
	log.last_attempt = now_datetime()
	target = KINDS[kind]["target"]

	existing = posting.find_synced_invoice(target, log.document_key)
	if existing:
		_mark(log, "Synced", target, existing)
		return "skipped"
	if kind == "Sales" and parse.to_bool(record.get("IsCancelled")):
		_mark(log, "Skipped", error=_("Bill is cancelled in eShopaid"))
		return "skipped"

	frappe.db.savepoint("wondersoft_post")
	try:
		doc = KINDS[kind]["post"](settings, record)
	except Exception as e:
		frappe.db.rollback(save_point="wondersoft_post")
		log.retry_count = (log.retry_count or 0) + 1
		detail = str(e) if isinstance(e, posting.PostingError) else traceback.format_exc()
		_mark(log, "Failed", error=detail)
		return "failed"

	_mark(log, "Synced", target, doc.name)
	return "synced"


def process_cancellation(record):
	"""Cancel the ERPNext invoice for a bill cancelled in eShopaid."""
	log = _get_log("Sales", record)
	if log is None:
		return "failed"
	if log.is_new():
		_fill_log(log, record)
	log.last_attempt = now_datetime()
	invoice = posting.find_synced_invoice("Sales Invoice", log.document_key)
	if not invoice:
		if log.status == "Cancelled":
			return "skipped"
		_mark(log, "Cancelled", error=_("Cancelled in eShopaid before it was posted"))
		return "synced"

	frappe.db.savepoint("wondersoft_cancel")
	try:
		posting.cancel_sales(invoice)
	except Exception:
		frappe.db.rollback(save_point="wondersoft_cancel")
		_mark(log, "Failed", "Sales Invoice", invoice, error=_("Could not cancel: {0}").format(traceback.format_exc()))
		return "failed"
	_mark(log, "Cancelled", "Sales Invoice", invoice)
	return "synced"


def _mark(log, status, reference_doctype=None, reference_name=None, error=None):
	log.status = status
	if reference_doctype:
		log.reference_doctype = reference_doctype
		log.reference_name = reference_name
	log.error = error
	log.save(ignore_permissions=True)
	frappe.db.commit()


# --------------------------------------------------------------------- retry


def retry_log(log_name):
	log = frappe.get_doc(LOG_DOCTYPE, log_name)
	if log.status not in ("Failed", "Pending"):
		frappe.throw(_("Only failed or pending documents can be retried"))
	record = json.loads(log.payload or "{}")
	settings = frappe.get_doc("Wondersoft Settings")
	return process_document(settings, log.document_type, record, force=True)
