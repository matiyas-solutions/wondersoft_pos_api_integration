"""Paging of master methods, which send no PageSummary. Run: python -m unittest (no site needed)."""

import unittest

from wondersoft_pos_api_integration.eshopaid import masters


class FakeClient:
	def __init__(self, pages):
		self.pages, self.calls = pages, 0

	def process(self, method, headers):
		self.calls += 1
		return self.pages(int(headers["HEADER_PAGENO"]))


def ok(rows):
	return {"Response": {"Result": "SUCCESS", "Customers": {"Customer": rows}}}


class TestPullAll(unittest.TestCase):
	def test_stops_on_no_data(self):
		client = FakeClient(lambda n: ok([{"CustomerCode": str(n)}]) if n <= 2 else
		                    {"Response": {"Result": "FAILURE", "FailureReason": "No Data Found"}})
		self.assertEqual([r["CustomerCode"] for r in masters.pull_all(client, "PullCustomers", {})], ["1", "2"])

	def test_stops_when_server_ignores_page_number(self):
		client = FakeClient(lambda n: ok([{"CustomerCode": "A"}, {"CustomerCode": "B"}]))
		self.assertEqual(len(list(masters.pull_all(client, "PullCustomers", {}))), 2)
		self.assertEqual(client.calls, 2)

	def test_single_record_is_unwrapped(self):
		client = FakeClient(lambda n: ok({"CustomerCode": "A"}) if n == 1 else ok([]))
		self.assertEqual(list(masters.pull_all(client, "PullCustomers", {})), [{"CustomerCode": "A"}])

	def test_stops_at_page_count_and_skips_page_summary(self):
		def page(n):
			return {"Response": {"Result": "SUCCESS", "Customers": {
				"PageSummary": {"PageCount": "2", "PageNo": str(n), "NodeCount": "1"}, "Customer": [{"CustomerCode": str(n)}]}}}
		client = FakeClient(page)
		self.assertEqual([r["CustomerCode"] for r in masters.pull_all(client, "PullCustomers", {})], ["1", "2"])
		self.assertEqual(client.calls, 2)


class TestCodes(unittest.TestCase):
	def test_supplier_key_is_the_code_bills_carry(self):
		# real UAT: bill SupplierCode 204 = master WSSupplierCode; master SupplierCode 199 = bill AlternateSupplierCode
		self.assertEqual(masters._code("Supplier", {"SupplierCode": "199", "WSSupplierCode": "204"}), "204")
		self.assertEqual(masters._code("Supplier", {"SupplierCode": "V1", "WSSupplierCode": ""}), "V1")
