"""Unit tests for eShopaid payload parsing. They need no site or database.

Run: python -m unittest wondersoft_pos_api_integration.eshopaid.test_parse
"""

import unittest
from datetime import date
from decimal import Decimal

from wondersoft_pos_api_integration.eshopaid import parse

# Trimmed from the PullSales sample in "API Document_Gadgets for ERP Next".
SALES_SAMPLE = {
	"Response": {
		"Result": "SUCCESS",
		"WsTransaction": {
			"PageSummary": {"PageCount": "3", "PageNo": "1", "NodeCount": "100"},
			"Sales": [
				{
					"DocDate": "20250605",
					"DocTime": "2025-06-05T13:01:18.687",
					"WSDN": "550250100SC00016",
					"StoreCode": "SFYAPP01",
					"TotalTax": "187.500",
					"TotalAmount": "1750.000",
					"ROD": "0.000",
					"TotalNet": "1750.000",
					"CancelledDate": "1900-01-01T00:00:00",
					"Items": {"Item": [{"Quantity": "1.000"}]},
					"Payments": {"Payment": {"PaymentMode": "Cash-Advance", "Amount": "1750.000"}},
				}
			],
		},
	}
}


class TestAsList(unittest.TestCase):
	def test_wrapped_list(self):
		self.assertEqual(len(parse.as_list({"Item": [{"a": 1}, {"a": 2}]}, "Item")), 2)

	def test_wrapped_single_object(self):
		self.assertEqual(parse.as_list({"Payment": {"Amount": "1"}}, "Payment"), [{"Amount": "1"}])

	def test_wrapper_without_key_name(self):
		self.assertEqual(parse.as_list({"Charge": [{"x": 1}]}), [{"x": 1}])

	def test_empty(self):
		for value in (None, "", [], {}):
			self.assertEqual(parse.as_list(value, "Item"), [])


class TestCasting(unittest.TestCase):
	def test_decimal_rounds_to_three_places(self):
		self.assertEqual(parse.to_decimal("1790.880000"), Decimal("1790.880"))
		self.assertEqual(parse.to_decimal("0.0005"), Decimal("0.001"))
		self.assertEqual(parse.to_decimal(""), Decimal(0))
		self.assertEqual(parse.to_decimal("-1899.000"), Decimal("-1899.000"))

	def test_bad_number_raises(self):
		with self.assertRaises(ValueError):
			parse.to_decimal("abc")

	def test_dates(self):
		self.assertEqual(parse.to_date("20250605"), date(2025, 6, 5))
		self.assertEqual(parse.to_date("2025-06-05"), date(2025, 6, 5))
		self.assertEqual(parse.to_date("2025-06-05T13:01:18.687"), date(2025, 6, 5))
		self.assertIsNone(parse.to_date("19000101"))
		self.assertIsNone(parse.to_date("1900-01-01T00:00:00"))
		self.assertIsNone(parse.to_date(""))

	def test_time(self):
		self.assertEqual(parse.to_time("2025-06-05T13:01:18.687"), "13:01:18")
		self.assertEqual(parse.to_time("2025-06-05 09:05"), "09:05:00")
		self.assertIsNone(parse.to_time("2025-06-05"))

	def test_first_skips_placeholders(self):
		self.assertEqual(parse.first({"a": "NA", "b": "0", "c": " X "}, "a", "b", "c"), "X")
		self.assertIsNone(parse.first({"a": ""}, "a", "missing"))


class TestTotals(unittest.TestCase):
	def test_sales_totals_balance(self):
		totals = parse.sales_totals(SALES_SAMPLE["Response"]["WsTransaction"]["Sales"][0])
		self.assertEqual(totals["base"], Decimal("1562.500"))
		self.assertEqual(totals["base"] + totals["tax"] + totals["rounding"], totals["grand_total"])

	def test_sales_totals_with_rounding(self):
		totals = parse.sales_totals({"TotalNet": "10.500", "TotalTax": "0.500", "ROD": "-0.002"})
		self.assertEqual(totals["base"], Decimal("10.002"))
		self.assertEqual(totals["base"] + totals["tax"] + totals["rounding"], Decimal("10.500"))

	def test_sales_return_is_negative(self):
		totals = parse.sales_totals({"TotalNet": "-1899.000", "TotalTax": "-90.429", "ROD": "0.000"})
		self.assertEqual(totals["base"], Decimal("-1808.571"))

	def test_purchase_return_sample(self):
		# PullPurchaseReturn sample: NetAmount 1790.88 + Rod 0.12 = InvoiceAmount 1791
		totals = parse.purchase_totals({"NetAmount": "1790.880000", "NetTax": "191.880000", "Rod": "0.120000"})
		self.assertEqual(totals["grand_total"], Decimal("1791.000"))
		self.assertEqual(totals["base"], Decimal("1599.000"))
		self.assertEqual(totals["base"] + totals["tax"] + totals["rounding"], totals["grand_total"])


class TestResponse(unittest.TestCase):
	def test_page_summary_and_documents(self):
		self.assertEqual(parse.page_summary(SALES_SAMPLE), (3, 1, 100))
		docs = parse.documents(SALES_SAMPLE)
		self.assertEqual(len(docs), 1)
		self.assertEqual(docs[0]["WSDN"], "550250100SC00016")
		self.assertEqual(len(parse.as_list(docs[0]["Payments"], "Payment")), 1)

	def test_single_document_as_object(self):
		body = {"Response": {"WsTransaction": {"Purchase": {"WSDN": "PD1", "NetAmount": "1"}}}}
		self.assertEqual(parse.documents(body), [{"WSDN": "PD1", "NetAmount": "1"}])

	def test_failure_body(self):
		body = {"Response": {"Result": "FAILURE", "FailureReason": "No Data Found"}}
		self.assertEqual(parse.documents(body), [])
		self.assertEqual(parse.page_summary(body), (0, 0, 0))


class TestXml(unittest.TestCase):
	def test_token_xml(self):
		body = parse.xml_to_dict(
			"<Response><Result>SUCCESS</Result><Access_Token>7AE8DEF</Access_Token></Response>"
		)
		self.assertEqual(body, {"Response": {"Result": "SUCCESS", "Access_Token": "7AE8DEF"}})

	def test_failure_xml(self):
		body = parse.xml_to_dict(
			"<Response><Result>FAILURE</Result><FailureReason>No Data Found</FailureReason></Response>"
		)
		self.assertEqual(body["Response"]["FailureReason"], "No Data Found")
		self.assertEqual(parse.documents(body), [])

	def test_sales_xml_matches_json_shape(self):
		xml = """<?xml version="1.0" encoding="utf-8"?>
		<Response xmlns="http://tempuri.org/"><Result>SUCCESS</Result><WsTransaction>
		  <PageSummary><PageCount>2</PageCount><PageNo>1</PageNo><NodeCount>2</NodeCount></PageSummary>
		  <Sales><WSDN>A1</WSDN><TotalNet>10.500</TotalNet>
		    <Items><Item><Quantity>1.000</Quantity></Item></Items>
		    <Payments><Payment><PaymentMode>Cash</PaymentMode><Amount>4.500</Amount></Payment>
		              <Payment><PaymentMode>CARD</PaymentMode><Amount>6.000</Amount></Payment></Payments>
		  </Sales>
		  <Sales><WSDN>A2</WSDN><TotalNet>1.000</TotalNet><Payments/></Sales>
		</WsTransaction></Response>"""
		body = parse.xml_to_dict(xml)
		self.assertEqual(parse.page_summary(body), (2, 1, 2))
		docs = parse.documents(body)
		self.assertEqual([d["WSDN"] for d in docs], ["A1", "A2"])
		self.assertEqual(len(parse.as_list(docs[0]["Payments"], "Payment")), 2)
		self.assertEqual(len(parse.as_list(docs[0]["Items"], "Item")), 1)
		self.assertEqual(parse.as_list(docs[1]["Payments"], "Payment"), [])

	def test_doctype_rejected(self):
		with self.assertRaises(ValueError):
			parse.xml_to_dict('<!DOCTYPE x [<!ENTITY a "b">]><Response>&a;</Response>')


if __name__ == "__main__":
	unittest.main()
