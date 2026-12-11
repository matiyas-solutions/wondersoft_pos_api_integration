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
		self.assertEqual(len(masters.pull_all(client, "PullCustomers", {})), 2)
		self.assertEqual(client.calls, 2)

	def test_single_record_is_unwrapped(self):
		client = FakeClient(lambda n: ok({"CustomerCode": "A"}) if n == 1 else ok([]))
		self.assertEqual(masters.pull_all(client, "PullCustomers", {}), [{"CustomerCode": "A"}])
