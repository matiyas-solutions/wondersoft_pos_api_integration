# Copyright (c) 2026, Matiyas Solutions LLP and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class WondersoftSettings(Document):
	def validate(self):
		self.validate_unique("store_mappings", "store_code", _("Store Code"))
		self.validate_unique("payment_mode_mappings", "eshopaid_payment_mode", _("eShopaid Payment Mode"))
		self.validate_items()
		self.validate_company_links()
		if self.days_per_request is not None and self.days_per_request < 1:
			self.days_per_request = 1
		if self.lookback_days is not None and self.lookback_days < 0:
			self.lookback_days = 0

	def validate_unique(self, table, field, label):
		seen = set()
		for row in self.get(table):
			key = (row.get(field) or "").strip().lower()
			if key in seen:
				frappe.throw(_("Row {0}: {1} {2} is repeated").format(row.idx, label, row.get(field)))
			seen.add(key)

	def validate_items(self):
		for field in ("sales_item", "purchase_item"):
			item = self.get(field)
			if item and frappe.db.get_value("Item", item, "is_stock_item"):
				frappe.throw(_("{0} must be a non-stock item").format(self.meta.get_label(field)))

	def validate_company_links(self):
		if not self.company:
			return
		for field in ("sales_vat_account", "purchase_vat_account", "round_off_account"):
			account = self.get(field)
			if account and frappe.db.get_value("Account", account, "company") != self.company:
				frappe.throw(_("{0} {1} does not belong to {2}").format(self.meta.get_label(field), account, self.company))
		cost_centers = [("default_cost_center", self.default_cost_center)] + [
			(f"store row {row.idx}", row.cost_center) for row in self.store_mappings
		]
		for label, cost_center in cost_centers:
			if cost_center and frappe.db.get_value("Cost Center", cost_center, "company") != self.company:
				frappe.throw(_("Cost Center {0} ({1}) does not belong to {2}").format(cost_center, label, self.company))

	def on_update(self):
		# Credentials may have changed: drop the cached token.
		from wondersoft_pos_api_integration.eshopaid.client import TOKEN_CACHE_KEY

		frappe.cache().delete_value(TOKEN_CACHE_KEY)
