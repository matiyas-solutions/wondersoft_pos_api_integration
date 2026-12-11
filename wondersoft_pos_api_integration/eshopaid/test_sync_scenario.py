"""End-to-end sync test against a fake eShopaid server.

It runs the real ``run_sync`` with ``requests.post`` patched, then checks the
invoices, payments, returns, cancellations and logs it produced.

Run on a development site only:
    bench --site <site> set-config allow_tests true
    bench --site <site> run-tests --module wondersoft_pos_api_integration.eshopaid.test_sync_scenario

Notes:
- The sync commits after every document, so the test data stays on the site. It is
  created under its own company "_Test Wondersoft LLC", with "_Test" masters.
- Wondersoft Settings is saved before the test and restored afterwards.
- The test refuses to run while Wondersoft Settings is enabled, to protect a live setup.
"""

import time
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate, today

from wondersoft_pos_api_integration.eshopaid import sync

COMPANY, ABBR = "_Test Wondersoft LLC", "_TW"
WALK_IN = "_Test Walk-in - Boulevard"
CASH, CARD = "_Test WS Cash", "_Test WS Card"


def _ensure(doctype, name, values):
	if not frappe.db.exists(doctype, name):
		frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True)
	return name


def _leaf(doctype):
	return frappe.db.get_value(doctype, {"is_group": 0}, "name")


def _make_masters():
	_ensure(
		"Company",
		COMPANY,
		{"company_name": COMPANY, "abbr": ABBR, "default_currency": "OMR", "country": "Oman", "chart_of_accounts": "Standard"},
	)
	year = getdate(today()).year
	if not frappe.db.get_value("Fiscal Year", {"year_start_date": ["<=", today()], "year_end_date": [">=", today()]}):
		_ensure("Fiscal Year", str(year), {"year": str(year), "year_start_date": f"{year}-01-01", "year_end_date": f"{year}-12-31"})

	acc = lambda **f: frappe.db.get_value("Account", {"company": COMPANY, **f}, "name")  # noqa: E731
	taxes_parent = acc(account_type="Tax", is_group=1) or acc(account_name="Duties and Taxes")
	for name in ("Output VAT 5%", "Input VAT 5%"):
		_ensure("Account", f"{name} - {ABBR}", {"account_name": name, "parent_account": taxes_parent, "company": COMPANY, "account_type": "Tax"})
	bank_parent = acc(account_type="Bank", is_group=1)
	bank = _ensure("Account", f"_Test WS Bank - {ABBR}", {"account_name": "_Test WS Bank", "parent_account": bank_parent, "company": COMPANY, "account_type": "Bank"})

	for code, field, account in (
		("_Test WS Retail Sales", "income_account", acc(account_name="Sales")),
		("_Test WS Purchases", "expense_account", acc(account_name="Cost of Goods Sold")),
	):
		_ensure("Item", code, {"item_code": code, "item_group": _leaf("Item Group"), "is_stock_item": 0, "stock_uom": "Nos",
		                       "item_defaults": [{"company": COMPANY, field: account}]})

	parent_cc = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 1}, "name")
	for label in ("Boulevard", "Warehouse"):
		_ensure("Cost Center", f"{label} - {ABBR}", {"cost_center_name": label, "parent_cost_center": parent_cc, "company": COMPANY})

	_ensure("Customer", WALK_IN, {"customer_name": WALK_IN, "customer_group": _leaf("Customer Group"), "territory": _leaf("Territory")})
	for mode, kind, account in ((CASH, "Cash", acc(account_type="Cash", is_group=0)), (CARD, "Bank", bank)):
		_ensure("Mode of Payment", mode, {"mode_of_payment": mode, "type": kind, "enabled": 1,
		                                   "accounts": [{"company": COMPANY, "default_account": account}]})
	return acc


class Response:
	status_code = 200

	def __init__(self, body):
		self.body = body
		self.text = ""

	def json(self):
		return self.body


class TestSyncScenario(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_single("Wondersoft Settings")
		if settings.enabled:
			raise RuntimeError("Wondersoft Settings is enabled on this site; not running the sync test here.")
		cls.saved_settings = settings.as_dict(no_default_fields=True)
		# as_dict() masks Password fields, so keep the real value separately
		cls.saved_password = settings.get_password("password", raise_exception=False)
		acc = _make_masters()
		settings.update({
			"enabled": 0, "base_url": "https://eshopaid.test/eShopaidService.svc", "username": "test", "password": "test",
			"company": COMPANY, "sync_start_date": today(), "days_per_request": 1, "page_size": 100, "lookback_days": 0,
			"sales_item": "_Test WS Retail Sales", "purchase_item": "_Test WS Purchases",
			"default_cost_center": frappe.db.get_value("Company", COMPANY, "cost_center"),
			"sales_vat_account": f"Output VAT 5% - {ABBR}", "purchase_vat_account": f"Input VAT 5% - {ABBR}",
			"round_off_account": acc(account_type="Round Off", is_group=0),
			"create_missing_parties": 1, "customer_group": _leaf("Customer Group"), "supplier_group": _leaf("Supplier Group"),
			"sync_sales": 1, "sync_sales_returns": 1, "sync_purchases": 1, "sync_purchase_returns": 1, "sync_cancelled_sales": 1,
			"sync_customers": 1, "sync_suppliers": 1, "sync_all_customers": 0,
		})
		settings.set("store_mappings", [
			{"store_code": "S501", "store_name": "Boulevard", "walk_in_customer": WALK_IN, "cost_center": f"Boulevard - {ABBR}"},
			{"store_code": "WH001", "store_name": "Warehouse", "cost_center": f"Warehouse - {ABBR}", "is_warehouse": 1},
		])
		settings.set("payment_mode_mappings", [
			{"eshopaid_payment_mode": "Cash", "treatment": "Payment", "mode_of_payment": CASH},
			{"eshopaid_payment_mode": "CARD", "treatment": "Payment", "mode_of_payment": CARD},
			{"eshopaid_payment_mode": "CREDIT", "treatment": "Credit"},
		])
		settings.save(ignore_permissions=True)
		# an interrupted earlier run can leave failed logs on the test-only stores, which the daily check would count
		frappe.db.delete("Wondersoft Sync Log", {"store_code": ["in", ["S501", "WH001"]], "status": ["in", ["Failed", "Pending"]]})
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		settings = frappe.get_single("Wondersoft Settings")
		saved = dict(cls.saved_settings)
		for table in ("store_mappings", "payment_mode_mappings"):
			settings.set(table, [{k: v for k, v in row.items() if k not in ("name", "parent", "parenttype", "parentfield", "idx", "doctype")}
			                     for row in saved.pop(table, [])])
		settings.update({k: v for k, v in saved.items() if k not in ("name", "doctype", "password")})
		settings.password = cls.saved_password
		settings.flags.ignore_mandatory = True
		settings.flags.ignore_validate = True
		settings.save(ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def test_full_sync(self):
		run = str(int(time.time() * 1000))[-8:]
		w = lambda n: f"T{run}{n}"  # noqa: E731
		day = getdate(today()).strftime("%Y%m%d")

		# DocNumber is the unique key. WSDN is deliberately shared by S7 and S8, as real
		# eShopaid data does for stores past bill 99999.
		def sale(n, net, tax, rod="0.000", payments=(), btype="B2C", store="S501", cust=None, cancelled="0", wsdn=None):
			return {
				"DocNumber": w(n), "WSDN": wsdn or f"W{run}{n}", "DocDate": day, "DocTime": f"{today()}T10:15:00.000", "StoreCode": store,
				"BusinessTransactionType": btype, "CustomerCode": cust or "0", "CustomerName": f"Cust {cust}",
				"TotalNet": net, "TotalTax": tax, "ROD": rod, "IsCancelled": cancelled, "DocNumber2": f"SC/{n}",
				"Payments": {"Payment": [{"PaymentModeCode": m, "PaymentMode": m, "Amount": a} for m, a in payments]},
			}

		def sales_return(n, ref, net, tax, payments):
			return {**sale(n, net, tax, payments=payments), "RefDocNumber": w(ref), "RefWSDN": f"W{run}{ref}"}

		data = {
			("PullSales", "Sales"): [
				sale("S1", "10.500", "0.500", payments=[("Cash", "10.500")]),
				sale("S2", "21.000", "1.000", rod="0.002", payments=[("Cash", "1.000"), ("CARD", "20.000")]),
				sale("S3", "15.750", "0.750", payments=[("Cash", "5.000"), ("CREDIT", "10.750")], cust=f"C{run}"),
				sale("S4", "105.000", "5.000", btype="B2B", store="WH001", cust=f"B{run}"),
				sale("S5", "5.250", "0.250", payments=[("Cash", "5.250")], cancelled="1"),
				sale("S6", "3.150", "0.150", payments=[("VOUCHER", "3.150")]),
				sale("S7", "2.100", "0.100", payments=[("Cash", "2.100")], wsdn=f"W{run}SHARED"),
				sale("S8", "4.200", "0.200", payments=[("CARD", "4.200")], wsdn=f"W{run}SHARED"),
			],
			("PullSales", "CancelledSales"): [{"DocNumber": w("S2"), "WSDN": f"W{run}S2", "DocDate": day, "StoreCode": "S501", "IsCancelled": "1"}],
			("PullSalesReturn", None): [
				sales_return("R1", "S1", "-5.250", "-0.250", [("Cash", "-5.250")]),
				# real UAT data sometimes sends the refund with a positive sign
				sales_return("R2", "S1", "-5.250", "-0.250", [("Cash", "5.250")]),
			],
			("PullPurchase", None): [{
				"DocNumber": w("P1"), "WSDN": f"W{run}P1", "GRNDate": day, "AlternateStoreCode": "WH001", "SupplierCode": f"V{run}",
				"SupplierName": f"Supplier {run}", "NetAmount": "105.000000", "NetTax": "5.000000", "Rod": "0.000",
				"InvoiceNumber": f"INV-{run}", "InvoiceDate": day,
			}],
			("PullPurchaseReturn", None): [{
				# real purchase returns carry no RefDocNumber: linked through a unique RefWSDN
				"DocNumber": w("PR1"), "WSDN": f"W{run}PR1", "DocDate": day, "GRNDate": day, "AlternateStoreCode": "WH001", "SupplierCode": f"V{run}",
				"NetAmount": "20.880000", "NetTax": "0.880000", "Rod": "0.120000", "RefWSDN": f"W{run}P1",
			}],
		}
		# Masters use their own layout (no WsTransaction, no PageSummary).
		masters_data = {
			"PullCustomers": ("Customers", "Customer", [
				{"CustomerCode": f"C{run}", "CustomerName": f"Credit Cust {run}", "AllowCredit": "1", "IsActive": "1",
				 "GSTIN": f"OM{run}", "CAMobile": "99999999"},
				{"CustomerCode": f"RT{run}", "CustomerName": "Retail shopper", "AllowCredit": "0", "IsActive": "1"},
				# same name as the first, different code: must become a second customer, not merge
				{"CustomerCode": f"C2{run}", "CustomerName": f"Credit Cust {run}", "AllowCredit": "1", "IsActive": "1"},
			]),
			"PullSupplier": ("Suppliers", "Supplier", [
				{"SupplierCode": f"V{run}", "SupplierName": f"Supplier {run}", "GSTNumber": f"OMV{run}", "IsActive": "1"},
			]),
		}
		requests_seen = []

		def fake_post(url, headers=None, **kwargs):
			method = headers["SERVICE_METHODNAME"]
			requests_seen.append(headers)
			if method == "GetToken":
				return Response({"Response": {"Result": "SUCCESS", "Access_Token": "TOKEN"}})
			self.assertEqual(headers["AUTHORIZATION"], "TOKEN")
			if method in masters_data:
				outer, inner, rows = masters_data[method]
				if headers["HEADER_PAGENO"] != "1":
					return Response({"Response": {"Result": "FAILURE", "FailureReason": "No Data Found"}})
				return Response({"Response": {"Result": "SUCCESS", "Continue": "N", outer: {inner: rows}}})
			docs = data.get((method, headers.get("HEADER_MODE")), [])
			page, size = int(headers["HEADER_PAGENO"]), 4  # 4 per page, so Sales spans 2 pages
			chunk = docs[(page - 1) * size : page * size]
			if not chunk:
				return Response({"Response": {"Result": "FAILURE", "FailureReason": "No Data Found"}})
			pages = (len(docs) + size - 1) // size
			key = "Purchase" if "Purchase" in method else "Sales"
			return Response({"Response": {"Result": "SUCCESS", "WsTransaction": {
				"PageSummary": {"PageCount": str(pages), "PageNo": str(page), "NodeCount": str(len(chunk))}, key: chunk}}})

		frappe.cache().delete_value("wondersoft_eshopaid_access_token")
		with mock.patch("wondersoft_pos_api_integration.eshopaid.client.requests.post", side_effect=fake_post):
			first = sync.run_sync(from_date=today(), to_date=today())
			second = sync.run_sync(from_date=today(), to_date=today())

		def invoice(n, doctype="Sales Invoice"):
			name = frappe.db.get_value(doctype, {"wondersoft_doc_number": w(n)}, "name")
			return frappe.get_doc(doctype, name) if name else None

		def log(prefix, n):
			return frappe.db.get_value("Wondersoft Sync Log", f"{prefix}-{w(n)}", ["status", "error"], as_dict=True)

		# request headers and paging
		data_requests = [h for h in requests_seen if h["SERVICE_METHODNAME"] not in ("GetToken", *masters_data)]
		self.assertTrue(all(h["HEADER_PAGESIZE"] == "100" for h in data_requests))
		self.assertIn("2", [h["HEADER_PAGENO"] for h in data_requests if h.get("HEADER_MODE") == "Sales"])
		self.assertEqual(first["Sales"], {"synced": 6, "failed": 1, "skipped": 1})

		# masters: suppliers without a store code, customers for all stores (blank code); retail customers are not added
		self.assertFalse(any("HEADER_STORECODE" in h for h in requests_seen if h["SERVICE_METHODNAME"] == "PullSupplier"))
		self.assertEqual({h["HEADER_STORECODE"] for h in requests_seen if h["SERVICE_METHODNAME"] == "PullCustomers"}, {""})
		self.assertEqual((first["Customers"]["created"], first["Customers"]["ignored"]), (2, 1))
		self.assertEqual(frappe.db.get_value("Customer", {"wondersoft_customer_code": f"C2{run}"}, "customer_name"), f"Credit Cust {run} (C2{run})")
		self.assertEqual(first["Suppliers"]["created"], 1)
		self.assertEqual(second["Customers"]["updated"] + second["Customers"]["unchanged"], 2)
		self.assertEqual(frappe.db.get_value("Customer", {"wondersoft_customer_code": f"C{run}"}, "tax_id"), f"OM{run}")
		self.assertFalse(frappe.db.exists("Customer", {"wondersoft_customer_code": f"RT{run}"}))
		self.assertEqual(frappe.db.get_value("Supplier", {"wondersoft_supplier_code": f"V{run}"}, "tax_id"), f"OMV{run}")

		s1 = invoice("S1")
		self.assertEqual((s1.customer, s1.is_pos, s1.grand_total, s1.outstanding_amount), (WALK_IN, 1, 10.5, 0))
		self.assertEqual([(t.account_head, t.tax_amount) for t in s1.taxes], [(f"Output VAT 5% - {ABBR}", 0.5)])
		self.assertEqual(s1.items[0].cost_center, f"Boulevard - {ABBR}")

		s2 = invoice("S2")
		self.assertEqual(s2.grand_total, 21.0)
		self.assertIn(("Rounding", 0.002), [(t.description, t.tax_amount) for t in s2.taxes])
		self.assertEqual(s2.docstatus, 2, "cancelled through CancelledSales")
		self.assertEqual(log("SAL", "S2").status, "Cancelled")

		s3 = invoice("S3")
		self.assertNotEqual(s3.customer, WALK_IN)
		self.assertEqual(s3.outstanding_amount, 10.75)
		self.assertTrue(frappe.db.exists("Customer", {"wondersoft_customer_code": f"C{run}"}))

		s4 = invoice("S4")
		self.assertEqual((s4.is_pos, s4.outstanding_amount, s4.cost_center), (0, 105.0, f"Warehouse - {ABBR}"))

		self.assertEqual(log("SAL", "S5").status, "Skipped")
		self.assertIsNone(invoice("S5"))
		self.assertEqual(log("SAL", "S6").status, "Failed")
		self.assertIn("VOUCHER", log("SAL", "S6").error)

		r1, r2 = invoice("R1"), invoice("R2")
		self.assertEqual((r1.return_against, r1.grand_total, r1.paid_amount, r1.outstanding_amount), (s1.name, -5.25, -5.25, 0))
		self.assertFalse(r2.return_against, "second partial return is standalone")
		self.assertEqual((r2.paid_amount, r2.outstanding_amount), (-5.25, 0), "positive refund sign handled")
		self.assertEqual(r2.wondersoft_ref_doc_number, w("S1"))

		# two different bills sharing one WSDN are both posted
		s7, s8 = invoice("S7"), invoice("S8")
		self.assertEqual((s7.grand_total, s8.grand_total), (2.1, 4.2))
		self.assertEqual(s7.wondersoft_wsdn, s8.wondersoft_wsdn)

		balance = frappe.db.sql(
			"select sum(debit - credit) from `tabGL Entry` where party=%s and is_cancelled=0 and voucher_no in %s",
			(WALK_IN, (s1.name, r1.name, r2.name)),
		)[0][0]
		self.assertEqual(round(balance or 0, 3), 0, "walk-in nets to zero")

		p1, pr1 = invoice("P1", "Purchase Invoice"), invoice("PR1", "Purchase Invoice")
		self.assertEqual((p1.grand_total, p1.total_taxes_and_charges, p1.bill_no), (105.0, 5.0, f"INV-{run}"))
		self.assertEqual((pr1.grand_total, pr1.return_against), (-21.0, p1.name))

		# idempotent: the second run posts nothing new
		self.assertTrue(all(counts.get("synced", 0) == 0 for counts in second.values()), second)

		# retry after the missing mapping is added
		settings = frappe.get_single("Wondersoft Settings")
		settings.append("payment_mode_mappings", {"eshopaid_payment_mode": "VOUCHER", "treatment": "Payment", "mode_of_payment": CASH})
		settings.save(ignore_permissions=True)
		sync.retry_log(f"SAL-{w('S6')}")
		self.assertEqual(log("SAL", "S6").status, "Synced")

		# daily check: once everything is posted, eShopaid and ERPNext agree for every store and type
		from wondersoft_pos_api_integration.wondersoft_pos_api_integration.report.wondersoft_daily_check import (
			wondersoft_daily_check as daily_check,
		)

		_cols, rows = daily_check.execute({"from_date": today(), "to_date": today(), "store_code": "S501"})
		self.assertTrue(rows)
		self.assertTrue(all(r.difference == 0 and r.not_posted == 0 for r in rows), rows)
