"""Custom fields this app adds to standard ERPNext doctypes."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def _wsdn_fields(insert_after):
	return [
		{
			# Unique key of the eShopaid document. WSDN is not unique (see parse.document_key).
			"fieldname": "wondersoft_doc_number",
			"label": "eShopaid DocNumber",
			"fieldtype": "Data",
			"insert_after": insert_after,
			"read_only": 1,
			"no_copy": 1,
			"search_index": 1,
			"translatable": 0,
		},
		{
			"fieldname": "wondersoft_ref_doc_number",
			"label": "eShopaid Original DocNumber",
			"fieldtype": "Data",
			"insert_after": "wondersoft_doc_number",
			"read_only": 1,
			"no_copy": 1,
			"depends_on": "is_return",
			"translatable": 0,
		},
		{
			"fieldname": "wondersoft_wsdn",
			"label": "eShopaid WSDN",
			"fieldtype": "Data",
			"insert_after": "wondersoft_ref_doc_number",
			"read_only": 1,
			"no_copy": 1,
			"search_index": 1,
			"allow_on_submit": 0,
			"translatable": 0,
		},
		{
			"fieldname": "wondersoft_ref_wsdn",
			"label": "eShopaid Original WSDN",
			"fieldtype": "Data",
			"insert_after": "wondersoft_wsdn",
			"read_only": 1,
			"no_copy": 1,
			"depends_on": "is_return",
			"translatable": 0,
		},
	]


CUSTOM_FIELDS = {
	"Sales Invoice": _wsdn_fields("return_against"),
	"Purchase Invoice": _wsdn_fields("return_against"),
	"Customer": [
		{
			"fieldname": "wondersoft_customer_code",
			"label": "eShopaid Customer Code",
			"fieldtype": "Data",
			"insert_after": "customer_group",
			"unique": 1,
			"no_copy": 1,
			"search_index": 1,
			"translatable": 0,
		}
	],
	"Supplier": [
		{
			"fieldname": "wondersoft_supplier_code",
			"label": "eShopaid Supplier Code",
			"fieldtype": "Data",
			"insert_after": "supplier_group",
			"unique": 1,
			"no_copy": 1,
			"search_index": 1,
			"translatable": 0,
		}
	],
}


def after_install():
	create_custom_fields(CUSTOM_FIELDS, update=True)


def after_migrate():
	create_custom_fields(CUSTOM_FIELDS, update=True)
