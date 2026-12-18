"""Helpers for reading eShopaid payloads.

eShopaid sends every value as a string, and child nodes are wrapped the XML way
(``{"Items": {"Item": [...]}}``), where a single row may come as an object rather
than a list. Nothing in this module touches the database, so it can be unit tested
without a site.
"""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# eShopaid uses 1900-01-01 as "no date".
_EMPTY_DATE_YEAR = 1900

AMOUNT_PLACES = 3  # OMR


def as_list(node, inner_key=None):
	"""Return the rows of a child node as a list of dicts.

	Accepts ``None``, a list, a single dict, or a wrapper such as
	``{"Item": [...]}`` / ``{"Item": {...}}``.
	"""
	if not node:
		return []
	if isinstance(node, list):
		return [row for row in node if isinstance(row, dict)]
	if isinstance(node, dict):
		if inner_key and inner_key in node:
			return as_list(node[inner_key])
		if not inner_key and len(node) == 1:
			only = next(iter(node.values()))
			if isinstance(only, list | dict):
				return as_list(only)
		return [node]
	return []


def to_decimal(value, places=AMOUNT_PLACES):
	if value is None:
		return Decimal(0)
	text = str(value).strip().replace(",", "")
	if not text:
		return Decimal(0)
	try:
		number = Decimal(text)
	except InvalidOperation:
		raise ValueError(f"Not a number: {value!r}")
	return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def to_float(value, places=AMOUNT_PLACES):
	return float(to_decimal(value, places))


def to_int(value):
	try:
		return int(to_decimal(value, 0))
	except ValueError:
		return 0


def to_bool(value):
	return str(value).strip().lower() in ("1", "true", "yes", "y")


def to_date(value):
	"""Parse ``YYYYMMDD``, ``YYYY-MM-DD`` or an ISO datetime. Returns None for blanks and 1900 dates."""
	if value in (None, ""):
		return None
	if isinstance(value, datetime):
		parsed = value.date()
	elif isinstance(value, date):
		parsed = value
	else:
		text = str(value).strip()
		parsed = None
		for fmt, length in (("%Y%m%d", 8), ("%Y-%m-%d", 10), ("%d-%m-%Y", 10)):
			try:
				parsed = datetime.strptime(text[:length], fmt).date()
				break
			except ValueError:
				continue
		if parsed is None:
			raise ValueError(f"Not a date: {value!r}")
	if parsed.year <= _EMPTY_DATE_YEAR:
		return None
	return parsed


def to_time(value):
	"""Return ``HH:MM:SS`` from ``2025-06-05T13:01:18.687`` or ``2025-06-05 13:01:18``, else None."""
	if not value:
		return None
	text = str(value).strip().replace("T", " ")
	parts = text.split(" ")
	if len(parts) < 2:
		return None
	clock = parts[1].split(".")[0]
	pieces = clock.split(":")
	if len(pieces) < 2 or not all(p.isdigit() for p in pieces):
		return None
	while len(pieces) < 3:
		pieces.append("00")
	return ":".join(p.zfill(2) for p in pieces[:3])


def first(record, *keys):
	"""First non-blank value among ``keys`` ("0" and "NA" count as blank)."""
	for key in keys:
		value = record.get(key)
		if value is None:
			continue
		text = str(value).strip()
		if text and text not in ("0", "NA"):
			return text
	return None


def document_key(record):
	"""Unique key of an eShopaid document.

	``WSDN`` is NOT unique in real data: it keeps only 5 digits of the bill number,
	so a store past bill 99999 gets the same WSDN for ten bills (165150..165159 all
	become ..._16515). ``DocNumber`` (e.g. 20261101_AVE_4_1_165150) carries the full
	date, store, terminal and bill number, so it is used as the key.
	"""
	return first(record, "DocNumber") or first(record, "WSDN")


def reference_key(record):
	"""Key of the original document a return points to (same format as document_key)."""
	return first(record, "RefDocNumber")


def sales_totals(record):
	"""Split a sales or sales-return bill into base, VAT and rounding.

	``TotalNet`` is the net payable after discounts and rounding, so
	base = TotalNet - TotalTax - ROD, and base + VAT + rounding equals the eShopaid total.
	"""
	grand = to_decimal(record.get("TotalNet"))
	tax = to_decimal(record.get("TotalTax"))
	rounding = to_decimal(record.get("ROD"))
	return {"grand_total": grand, "tax": tax, "rounding": rounding, "base": grand - tax - rounding}


def purchase_totals(record):
	"""Split a GRN or purchase return into base, VAT and rounding.

	``NetAmount`` includes tax; ``Rod`` is added on top (sample: 1790.88 + 0.12 = InvoiceAmount 1791).
	"""
	net = to_decimal(record.get("NetAmount"))
	tax = to_decimal(record.get("NetTax"))
	rounding = to_decimal(record.get("Rod") or record.get("ROD"))
	return {"grand_total": net + rounding, "tax": tax, "rounding": rounding, "base": net - tax}


def xml_to_dict(text):
	"""Convert an eShopaid XML response into the same shape as its JSON response.

	Repeated child tags become lists, leaf elements become strings, and namespaces
	are dropped. Documents with a DOCTYPE are rejected (no entity tricks from the wire).
	"""
	import xml.etree.ElementTree as ET

	if "<!DOCTYPE" in text[:2000].upper():
		raise ValueError("XML with a DOCTYPE is not accepted")
	root = ET.fromstring(text)

	def tag(element):
		return element.tag.rsplit("}", 1)[-1]

	def convert(element):
		children = list(element)
		if not children:
			return (element.text or "").strip()
		result = {}
		for child in children:
			key, value = tag(child), convert(child)
			if key in result:
				if not isinstance(result[key], list):
					result[key] = [result[key]]
				result[key].append(value)
			else:
				result[key] = value
		return result

	return {tag(root): convert(root)}


def page_summary(response_body):
	"""Return (page_count, page_no, node_count) from ``Response.WsTransaction.PageSummary``."""
	summary = ((response_body or {}).get("Response") or {}).get("WsTransaction", {}).get("PageSummary") or {}
	return to_int(summary.get("PageCount")), to_int(summary.get("PageNo")), to_int(summary.get("NodeCount"))


def documents(response_body):
	"""Return the document list from ``Response.WsTransaction`` (``Sales`` or ``Purchase``)."""
	transaction = ((response_body or {}).get("Response") or {}).get("WsTransaction") or {}
	if not isinstance(transaction, dict):
		return []
	for key, value in transaction.items():
		if key == "PageSummary":
			continue
		if isinstance(value, list | dict):
			return as_list(value)
	return []
