# Wondersoft (eShopaid) → ERPNext integration

Frappe/ERPNext **v16** app. Retail client in **Oman** (VAT 5%, OMR, 3 decimals). The client used Wondersoft POS with manual entry into Tally, and is moving its accounting to ERPNext.

## Scope
- **Accounting only.** Post amounts, with no item-wise or stock detail.
- **One-way sync**, eShopaid → ERPNext. Nothing is written back.
- The client has **12 retail outlets**, each with its own store code, plus **1 warehouse** that bills B2B customers.
- Data to sync: sales, sales returns, purchases (GRN), purchase returns, and the B2B customer and supplier masters.
- Customers and suppliers can also be created directly in ERPNext; these are never synced back.

## ERPNext mapping
| eShopaid | ERPNext |
|---|---|
| B2B sales (warehouse) | Sales Invoice, one per bill, against the real customer |
| Retail POS sales | Sales Invoice, `is_pos=1`, one per bill, against a walk-in customer per store (e.g. `Walk-in – Boulevard`); payments table has one row per eShopaid PaymentMode |
| Sales return (SR code, negative qty) | Credit Note (`is_return=1`), with negative payment rows |
| Purchase (GRN) | Purchase Invoice (OtherCharges → taxes and charges) |
| Purchase return (DocType InternalPurchaseReturn) | Debit Note (`is_return=1`) |
| Customer / Supplier (`PullCustomer`, `PullSupplier`) | Customer / Supplier |

- Every document uses **one generic non-stock item** (e.g. "Retail Sales", "Purchases") with qty 1 and rate = base amount, plus VAT.
- Each store maps to a cost centre and a walk-in customer. The mapping lives in settings.
- A fully paid POS bill leaves the walk-in customer balance at zero.
- **Credit settlement** on a retail bill: Wondersoft confirmed that credit comes as a row in the Payments node, along with the customer code. Post the bill to that customer and leave the credit part outstanding (POS allows paid < grand total). If a credit bill ever arrives without a customer code, keep it on walk-in, log a warning, and let the client clear it manually.
- **Returns:** a sales return references its original invoice, and a purchase return references its original GRN. Set `return_against` when the original has been synced. If the original is older than the sync start date, post the return without it.
- **Cancelled sales:** bills are never modified in eShopaid. Cancellations come from a separate method. Cancel the synced ERPNext invoice, or post a credit note if the period is closed.
- **Discounts, charges and rounding:** item discounts come per line (`ItemDiscounts`). Other charges such as transport come in `OtherCharges` / `OtherChargeDetails`, and a rounding amount is included. The generic item's amount must be net of discounts, so ERPNext's total matches the eShopaid bill total.
- **Idempotency:** the key is **`DocNumber`**, not `WSDN`. It is stored in `wondersoft_doc_number`, and any document already synced is skipped. `WSDN` is **not unique** in real data: it keeps only 5 digits of the bill number, so for stores past bill 99,999 (AV, MOO) ten bills share one WSDN (165150..165159 → `_16515`). Returns link through `RefDocNumber`, with a fallback to `RefWSDN` only when exactly one invoice matches it.
- Prefer Sales and Purchase Invoices over Journal Entries, so the VAT reports and reconciliation keep working.

## eShopaid API (from "API Document_Gadgets for ERP Next")
- **Token:** `POST https://<ServerIP>/eShopaidService.svc/Token` with headers `SERVICE_METHODNAME=GetToken`, `Username`, `Password`. Returns `Access_Token`, valid for **30 minutes**.
- **Data:** `POST .../ProcessData`. All parameters go in **headers**:
  - `SERVICE_METHODNAME`: `PullSales` | `PullSalesReturn` | `PullPurchase` | `PullPurchaseReturn`
  - `AUTHORIZATION`: the token
  - `HEADER_FROMDATE`, `HEADER_TODATE`: `YYYYMMDD`
  - `HEADER_STORECODE`: optional
  - `HEADER_PAGENO`
- **PullSales extras:** `HEADER_MODE` (`Sales` | `ModifiedSales` | `CancelledSales`), `HEADER_FROMTIME`, `HEADER_B2BFLAG` (B2B, or day-end consolidated B2C), `HEADER_CHANNELTYPE_CODE`.
- Responses come as JSON or XML, and **every value is a string**, so cast numbers and dates explicitly. The API document calls `WSDN` the document key, but it is not unique (see Idempotency). Use `DocNumber`.
- **Child nodes:**
  - Sales: Items (with ItemDiscounts), Payments, OtherCharges / OtherChargeDetails
  - Sales Return: Items, Customers, Payments
  - Purchase: Items, OtherCharges (header carries the supplier code and VAT)
  - Purchase Return: Items
- **Other methods:** `PullStores` (store and warehouse codes), `PullCustomer`, `PullSupplier`. Their documentation is still to come.
- **Paging:** the response carries the total page count and the record count. Loop `HEADER_PAGENO` until the last page.
- **Limit:** Wondersoft wrote "Maximum date range per call: 100 records". This most likely means 100 records per page, but it is not confirmed. Keep the date window configurable.
- **Token:** Wondersoft recommends reusing the token until it expires. Cache it and request a new one on expiry or on an auth error, with one retry.
- **Bills are pulled bill-wise.** Returns come only through `PullSalesReturn`, never as minus lines in `PullSales`, so there is no double-posting risk.
- **Known document issues:** the "Response Codes" section is missing, and `ERPCode4ROD` and `HSNCode` are wrongly typed as dates. Wondersoft will send corrected versions of both.

## Planned components
1. Settings (single doctype): base URL, credentials, sync start date, schedule, generic items, VAT template
2. Store mapping (child table): store code → walk-in customer, cost centre, branch. Can be seeded from `PullStores`.
3. Payment mode mapping: eShopaid PaymentMode → Mode of Payment / account
4. Sync log doctype: WSDN, doc type, status, error, raw payload, retry
5. API client: token cache (reuse until expiry, refresh on auth error), paging from response headers, string → number/date casting
6. Posting functions for each of the 4 document types, plus cancelled bills
7. Scheduler job and a "Sync now" button
8. Daily check report: eShopaid totals vs ERPNext totals per store and payment mode
9. Customer and supplier sync through `PullCustomer` / `PullSupplier`

## Code layout
- `eshopaid/parse.py`: pure helpers (string casting, `{"Items": {"Item": ...}}` unwrapping, totals split). Tests live in `eshopaid/test_parse.py`, run with `python -m unittest`, and need no site.
- `eshopaid/client.py`: Token + ProcessData, token cache, paging via `PageSummary.PageCount`. "No Data Found" and "page number should not exceed range" mean "no more data".
- `eshopaid/posting.py`: one eShopaid document becomes one submitted invoice. All amounts are normalised to the document direction first, then the return sign is applied once.
  - Sales: base = `TotalNet − TotalTax − ROD`. Purchase: total = `NetAmount + Rod`, VAT = `NetTax`.
  - VAT and rounding post as "Actual" rows. `flags.dont_auto_add_taxes` and `flags.ignore_pos_profile` stop ERPNext from adding template taxes or POS profile values.
  - The grand total is checked against eShopaid before submit.
  - A return gets `return_against` only when it is the first return against that original (qty 1 generic item). Later returns post as standalone notes that carry `wondersoft_ref_wsdn`.
- `eshopaid/sync.py`: date window per document type (last synced date minus lookback, never before the start date), one Sync Log per WSDN, savepoint per document, and the window advances only after a whole chunk is read. Run order: Sales, Purchase, Sales Return, Purchase Return, Cancelled Sales.
- `eshopaid/api.py`: Test Connection, Sync Now / date range, Retry.
- `eshopaid/test_sync_scenario.py`: end-to-end test with a fake eShopaid server (patched `requests.post`). It covers cash, split + rounding, credit, B2B, a pre-cancelled bill, an unmapped mode + retry, first and second returns, GRN and debit note, CancelledSales, and idempotency. It creates its own `_Test Wondersoft LLC` company, restores Wondersoft Settings afterwards, and refuses to run while the sync is enabled. Run: `bench --site <dev-site> run-tests --module wondersoft_pos_api_integration.eshopaid.test_sync_scenario`.
- **UAT (from Wondersoft, Dec 2026):** the base URL path is `.../eShopaidRestServiceUAT/eshopaidservice.svc`, and requests send `HEADER_PAGESIZE` (max 100; setting "Records per Page"). Their GetToken sample uses `Content-Type: application/xml`, so the client reads XML or JSON (`parse.xml_to_dict`). Credentials live only in Wondersoft Settings, never in the repo.
- `install.py`: custom fields `wondersoft_doc_number` / `wondersoft_ref_doc_number` (the keys) and `wondersoft_wsdn` / `wondersoft_ref_wsdn` (for reference) on Sales and Purchase Invoice, `wondersoft_customer_code` (Customer), `wondersoft_supplier_code` (Supplier).
- Doctypes: Wondersoft Settings (single), Wondersoft Store Mapping, Wondersoft Payment Mode Mapping, Wondersoft Sync Log (named `SAL-/SRT-/PUR-/PRT-<DocNumber>`).

## Real UAT data (checked Dec 2026)
- **Transport:** the server answers JSON. The certificate is valid. Requests need an empty body (`Content-Length: 0`, otherwise HTTP 411).
- **Speed and volume:** responses are slow and uneven (15–46 s for the same call), so the timeout is 300 s with one retry. Volume is about 14,500 sales a month (about 480 a day, 8 pages a day) and about 30 sales returns a day.
- **Stores:** store codes are short letters (`AV`, `MOO`, `MGM`, `NNM`, `MAB`, `MOM`, `CCS`, `AAB`, `SGM`, …). The warehouse is `WH` (`StoreCode` on B2B sales, `AlternateStoreCode` on purchases).
- **Payment modes:** `PaymentModeCode` values are `CASH`, `CC` (label CreditCard, ModeType = card brand) and `Credit`.
- **Sales totals:** `TotalNet` = sum of payments on every bill checked, and `ROD` was always 0. Transport charges (`ShippingCharge`, `OtherCharges.Charge` ChargeType DEBIT) are inside `TotalNet` and carry **no VAT** (`TaxableValue` excludes them). They currently post inside the sales item amount.
- **B2B and credit:** B2B bills come from store `WH`, paid with `Credit` and carrying a customer code. Some B2C bills carry `CustomerCode = MURS001` with a different `WSCustomerCode` on each bill. They are fully paid, so they post to walk-in.
- **Sales returns:** each one has `RefWSDN`. **The payment sign is inconsistent** (some refunds come as +, some as −, against a negative `TotalNet`), so posting uses the absolute payment amount.
- **Purchase returns:** `DocType = Return`, and `RefWSDN` is **empty**. They therefore always post as standalone debit notes.
- **Purchase paging:** `PullPurchase` returns 10 per page even with `HEADER_PAGESIZE: 100`.
- **Cancelled sales:** `PullSales` with `HEADER_MODE = CancelledSales` works. `IsCancelled = 1` and `CancelledDate` is set.

## Promised by Wondersoft (not received yet)
- Test base URL, username, password and sample data. Live access follows test sign-off.
- Store code list (also available from `PullStores`) and PaymentMode code list
- `PullCustomer` / `PullSupplier` documentation, and confirmation of a modified-since filter
- The Response Codes section and the corrected field types
- IP whitelisting is handled by the client's IT team, not Wondersoft.

## Still unclear (do not guess these; leave them configurable)
- Time zone of the dates and times, and whether amounts are VAT-inclusive. Wondersoft's answer was "as per application configuration".
- What `HEADER_B2BFLAG` really separates. The answer ("separates B2B both warehouse bills and retail store bills") is ambiguous: can retail stores also issue B2B bills? Until this is clear, classify bills by store code and treat the flag as secondary.
- The method name and fields for cancelled sales (`HEADER_MODE=CancelledSales` or a separate method?), and the cancellation date
- The field names for the rounding amount and the return → original reference
- Whether OtherCharges carry VAT

## Conventions
- Keep everything inside this app, with no changes to other apps. The source code is handed over to the client.
- Do not put commercial or internal notes in this repository.
