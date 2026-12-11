"""HTTP client for the eShopaid service (Token + ProcessData)."""

import frappe
import requests
from frappe import _

from wondersoft_pos_api_integration.eshopaid import parse

TOKEN_CACHE_KEY = "wondersoft_eshopaid_access_token"
# Tokens live 1800 seconds. Wondersoft asks us to reuse a token until it expires,
# so cache it for slightly less and also refresh on an auth failure.
TOKEN_CACHE_SECONDS = 1800 - 60

# FailureReason texts that mean "nothing more to read" rather than an error.
EMPTY_RESULT_MARKERS = ("no data found", "should not exceed range")
AUTH_FAILURE_MARKERS = ("token", "unauthori", "expired", "authenticat")

MAX_PAGES = 10000  # safety stop if PageSummary is missing and the API never says "no data"


class EshopaidAPIError(Exception):
	pass


class EshopaidClient:
	def __init__(self, settings=None):
		self.settings = settings or frappe.get_single("Wondersoft Settings")
		base_url = (self.settings.base_url or "").strip().rstrip("/")
		if not base_url:
			frappe.throw(_("Set the eShopaid Base URL in Wondersoft Settings."))
		self.base_url = base_url
		self.timeout = self.settings.request_timeout or 300
		self.verify = bool(self.settings.verify_ssl)
		self.page_size = self.settings.page_size or 100

	# ------------------------------------------------------------------ token

	def get_token(self, force_refresh=False):
		cache = frappe.cache()
		if not force_refresh:
			token = cache.get_value(TOKEN_CACHE_KEY)
			if token:
				return token

		headers = {
			"SERVICE_METHODNAME": "GetToken",
			"Username": self.settings.username or "",
			"Password": self.settings.get_password("password", raise_exception=False) or "",
		}
		body = self._post("Token", headers)
		response = body.get("Response") or {}
		token = response.get("Access_Token")
		if response.get("Result") != "SUCCESS" or not token:
			raise EshopaidAPIError(
				_("eShopaid token request failed: {0}").format(response.get("FailureReason") or body)
			)
		cache.set_value(TOKEN_CACHE_KEY, token, expires_in_sec=TOKEN_CACHE_SECONDS)
		return token

	# ------------------------------------------------------------------- data

	def pull_page(self, method, from_date, to_date, page_no, extra_headers=None):
		"""Fetch one page. Returns (documents, page_count, raw_body)."""
		for attempt in (1, 2):
			headers = {
				"SERVICE_METHODNAME": method,
				"AUTHORIZATION": self.get_token(force_refresh=attempt == 2),
				"HEADER_FROMDATE": from_date.strftime("%Y%m%d"),
				"HEADER_TODATE": to_date.strftime("%Y%m%d"),
				"HEADER_PAGENO": str(page_no),
				"HEADER_PAGESIZE": str(self.page_size),
			}
			headers.update(extra_headers or {})
			body = self._post("ProcessData", headers)
			response = body.get("Response") or {}
			if response.get("Result") == "SUCCESS":
				page_count, _page_no, _nodes = parse.page_summary(body)
				return parse.documents(body), page_count, body

			reason = str(response.get("FailureReason") or "")
			lowered = reason.lower()
			if any(marker in lowered for marker in EMPTY_RESULT_MARKERS):
				return [], 0, body
			if attempt == 1 and any(marker in lowered for marker in AUTH_FAILURE_MARKERS):
				continue  # token expired early: refresh once and retry
			raise EshopaidAPIError(_("{0} failed: {1}").format(method, reason or body))
		raise EshopaidAPIError(_("{0} failed after refreshing the token").format(method))

	def iter_documents(self, method, from_date, to_date, extra_headers=None):
		"""Yield every document for the date range, walking all pages."""
		page_no = 1
		while page_no <= MAX_PAGES:
			docs, page_count, _body = self.pull_page(method, from_date, to_date, page_no, extra_headers)
			if not docs:
				return
			yield from docs
			if page_count and page_no >= page_count:
				return
			page_no += 1

	def process(self, method, extra_headers=None, force_refresh=False):
		"""Raw ProcessData call for any method. Returns the parsed body."""
		headers = {
			"SERVICE_METHODNAME": method,
			"AUTHORIZATION": self.get_token(force_refresh=force_refresh),
			**(extra_headers or {}),
		}
		return self._post("ProcessData", headers)

	# --------------------------------------------------------------- transport

	def _post(self, endpoint, headers):
		url = f"{self.base_url}/{endpoint}"
		headers = {"Content-Type": "application/json", "Accept": "application/json", **headers}
		# UAT answers the same request in 15 s one time and 45+ s the next, so a timeout gets one retry.
		for attempt in (1, 2):
			try:
				# Empty body on purpose: eShopaid's IIS rejects a POST without Content-Length (HTTP 411).
				resp = requests.post(url, headers=headers, data=b"", timeout=self.timeout, verify=self.verify)
				break
			except requests.Timeout as e:
				if attempt == 2:
					raise EshopaidAPIError(_("eShopaid timed out twice at {0}: {1}").format(url, e))
			except requests.RequestException as e:
				raise EshopaidAPIError(_("Could not reach eShopaid at {0}: {1}").format(url, e))

		if resp.status_code in (401, 403) and endpoint != "Token":
			return {"Response": {"Result": "FAILURE", "FailureReason": f"HTTP {resp.status_code} token"}}
		if resp.status_code >= 400:
			raise EshopaidAPIError(
				_("eShopaid returned HTTP {0} for {1}: {2}").format(resp.status_code, url, resp.text[:500])
			)
		# eShopaid answers in JSON or XML; accept either.
		text = (resp.text or "").lstrip("﻿").strip()
		try:
			if text.startswith("<"):
				return parse.xml_to_dict(text)
			return resp.json()
		except ValueError as e:
			raise EshopaidAPIError(
				_("Could not read the eShopaid response for {0} ({1}): {2}").format(endpoint, e, text[:500])
			)
