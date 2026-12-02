# Copyright (c) 2026, Matiyas Solutions LLP and contributors
# For license information, please see license.txt

from frappe.model.document import Document

NAME_PREFIX = {
	"Sales": "SAL",
	"Sales Return": "SRT",
	"Purchase": "PUR",
	"Purchase Return": "PRT",
}


def log_name(document_type, document_key):
	"""One log per eShopaid document: the type prefix plus its DocNumber."""
	return f"{NAME_PREFIX[document_type]}-{document_key}"


class WondersoftSyncLog(Document):
	def autoname(self):
		self.name = log_name(self.document_type, self.document_key)
