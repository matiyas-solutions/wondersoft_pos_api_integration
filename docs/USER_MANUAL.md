# Wondersoft (eShopaid) → ERPNext Integration: User Manual

This manual covers how to set up the integration and how to use it day to day.

- **Part A (Setup)** is for the ERPNext administrator. It is done once, and again whenever a store or payment mode is added.
- **Part B (Daily use)** is for the accounts team.

---

## 1. What the integration does

The integration copies accounting entries from eShopaid into ERPNext automatically, **every hour**. It only reads from eShopaid and never sends anything back.

| In eShopaid | Becomes in ERPNext |
|---|---|
| Retail sale at a store | Sales Invoice (POS) on the store's walk-in customer, with one payment row per payment mode |
| B2B sale from the warehouse | Sales Invoice on the real customer, left unpaid (credit) |
| Sales return | Credit Note (return Sales Invoice) |
| Purchase (GRN) | Purchase Invoice |
| Purchase return | Debit Note (return Purchase Invoice) |
| Cancelled bill | The ERPNext Sales Invoice is cancelled |

**Amounts only.** Every invoice has one line with a general item (for example "Retail Sales" or "Purchases"), plus a VAT line. It carries no item-wise or stock detail. The invoice total always equals the eShopaid bill total.

**Credit bills.** When a retail bill is paid partly or fully on credit, it is posted to the customer on the bill, and the credit part is left outstanding on that customer.

**Nothing is posted twice.** Every eShopaid document is recorded in the **Wondersoft Sync Log**. A document that is already posted is always skipped, even when eShopaid sends it again.

---

## Part A: Setup (ERPNext administrator)

### 2. Before you start

Create these in ERPNext first. They are selected in the settings.

| What | Notes |
|---|---|
| **Two non-stock items** | For example "Retail Sales" and "Purchases". Untick *Maintain Stock*. In *Item Defaults*, set the company's income account on the sales item and the expense account on the purchase item. |
| **VAT accounts** | An Output VAT account and an Input VAT account, with *Account Type* = Tax. |
| **Round Off account** | Usually the company's existing "Round Off" account. |
| **One cost centre per store** | And one for the warehouse. |
| **One walk-in customer per store** | For example "Walk-in - AV". All retail bills of that store go to this customer. |
| **Modes of Payment** | For example Cash and Credit Card. Each one needs a default account for the company (*Mode of Payment > Accounts*). |
| **Customer Group / Supplier Group** | Used when the integration creates a new customer or supplier. |

### 3. Open the settings

Search for **Wondersoft Settings** in the awesome bar.

#### 3.1 eShopaid Connection

| Field | What to enter |
|---|---|
| **Base URL** | The eShopaid service address supplied by Wondersoft, ending in `eshopaidservice.svc` |
| **Username / Password** | The API user supplied by Wondersoft |
| **Verify SSL Certificate** | Keep ticked. Untick only for a test server with a self-signed certificate. |
| **Request Timeout (seconds)** | Keep 300 |

Save, then click **Test Connection**. You should see *"Connected. eShopaid issued an access token."*

#### 3.2 Sync

| Field | What to enter |
|---|---|
| **Company** | The company the invoices are posted in |
| **Sync Start Date** | The first date to bring in. Nothing dated earlier is ever pulled. |
| **Days per Request** | Keep 1 |
| **Records per Page** | Keep 100 |
| **Lookback Days** | Keep 2. Each run re-reads the last 2 days, to catch late bills. Bills already posted are skipped. |
| **Sales / Sales Returns / Purchases (GRN) / Purchase Returns / Cancelled Sales** | Tick the document types to sync |
| **Customers / Suppliers** | Tick to keep customer and supplier details (name, VAT number, active) updated from eShopaid. They run before the bills in every sync. |

#### 3.3 Posting

| Field | What to enter |
|---|---|
| **Sales Item / Purchase Item** | The two non-stock items from section 2 |
| **Default Cost Center** | Used when a store row has no cost centre |
| **Output VAT Account / Input VAT Account** | The VAT accounts from section 2 |
| **Round Off Account** | Receives eShopaid's rounding difference |

#### 3.4 Customers and Suppliers

| Field | What to enter |
|---|---|
| **Create Missing Customers and Suppliers** | When ticked, a B2B or credit customer, or a supplier, that is not yet in ERPNext is created automatically from the bill. When unticked, that bill fails until you create the party yourself. |
| **Sync All eShopaid Customers** | Keep unticked. Unticked, the customer sync only updates customers already in ERPNext and adds credit customers. Ticked, it adds every eShopaid customer, including retail shoppers. |
| **Customer Group / Supplier Group** | The group for parties the integration creates |

All suppliers are brought in. Credit limits are not copied from eShopaid: set them in ERPNext if you want them.

- **Same name, different code:** when a new customer or supplier has the same name as one already in ERPNext, its eShopaid code is added to its name, for example "RAJU (938)". Two different parties are never merged.
- **Older customers:** the customer sync brings in customers created or changed from the **Sync Start Date** onwards. To also update older customers, run **Sync Date Range** once, with only *Customers* ticked, from an early date. The full list is large (about 165,000), so this can take a few hours.

Each customer and supplier has an **eShopaid Customer Code** / **eShopaid Supplier Code** field. The integration finds the party through this code. If you create a customer or supplier by hand for an existing eShopaid code, fill in this field.

#### 3.5 Stores

Add **one row per eShopaid store**, including the warehouse.

| Column | What to enter |
|---|---|
| **eShopaid Store Code** | Exactly as in eShopaid, for example `AV`, `MOO`, `WH` |
| **Store Name** | For your reference |
| **Walk-in Customer** | The store's walk-in customer. Leave empty for the warehouse. |
| **Cost Center** | The store's cost centre |
| **Is Warehouse** | Tick for the warehouse row |

A bill from a store that is not in this table is **not posted**. It shows in the Sync Log as *Failed* with the message "Store … is not mapped".

#### 3.6 Payment Modes

Add **one row per eShopaid payment mode**.

| Column | What to enter |
|---|---|
| **eShopaid Payment Mode** | The eShopaid payment code, for example `CASH`, `CC`, `Credit` (capitals don't matter) |
| **Treatment** | **Payment**: posted as a payment on the invoice. **Credit**: left outstanding on the customer. **Ignore**: skipped. |
| **Mode of Payment** | The ERPNext Mode of Payment. Needed when Treatment is Payment. |

Typical setup:

| eShopaid Payment Mode | Treatment | Mode of Payment |
|---|---|---|
| CASH | Payment | Cash |
| CC | Payment | Credit Card |
| CreditCard | Payment | Credit Card |
| Credit | Credit | *(leave empty)* |

Card refunds on sales returns arrive as `CreditCard`, while card payments on sales arrive as `CC`. Keep both rows.

A bill with a payment mode that is not in this table is **not posted**. It shows as *Failed* with the message "Payment mode … is not mapped".

#### 3.7 Switch it on

1. Do a trial first. Click **Sync Date Range**, pick one recent day, and check the result (see section 6).
2. When the trial is correct, tick **Enabled** and save. The sync now runs **every hour**.

> The hourly sync needs the ERPNext scheduler and background workers to be running. On a hosted server they normally are. Check with your system administrator if the sync never runs.

---

## Part B: Daily use (accounts team)

### 4. Buttons on Wondersoft Settings

| Button | What it does |
|---|---|
| **Test Connection** | Checks that ERPNext can log in to eShopaid |
| **Test Master APIs** | Checks the eShopaid store, payment mode, customer and supplier APIs, and shows for each whether it works, plus a sample record. It only reads and posts nothing. |
| **Sync Now** | Runs the sync immediately, instead of waiting for the next hour |
| **Sync Date Range** | Pulls a chosen period, for example to bring in an older day. Leave *Documents* empty for all types, or pick only some. |

The sync runs in the background. Progress appears in the **Wondersoft Sync Log**.

The **Sync Status** section at the bottom of the settings shows when the sync last ran, and the date up to which each document type has been brought in.

### 5. The Wondersoft Sync Log

Search for **Wondersoft Sync Log**. There is one row for every eShopaid document.

| Status | Meaning | What to do |
|---|---|---|
| **Synced** (green) | Posted in ERPNext. *Reference Name* links to the invoice. | Nothing |
| **Failed** (red) | Not posted. The reason is in the *Error* box. | Fix the cause, then click **Retry** (section 7) |
| **Pending** (orange) | Picked up but not finished yet | Wait for the next run, or click **Retry** |
| **Skipped** (grey) | Deliberately not posted, for example a bill that was already cancelled in eShopaid | Nothing |
| **Cancelled** | The bill was cancelled in eShopaid, so its ERPNext invoice was cancelled | Nothing |

Useful filters: **Status = Failed**, **Document Date**, **Store Code**, **Document Type**.

Each log also keeps the original **eShopaid Payload** (collapsed at the bottom). Use it when checking a bill against eShopaid.

### 6. Daily check (recommended)

Every morning:

1. Open **Wondersoft Sync Log**, filter **Status = Failed**, and fix anything listed (section 7).
2. Open the **Wondersoft Daily Check** report. It opens on yesterday and shows, for each store and document type, the eShopaid count and total next to the ERPNext count and total. **Difference** and **Not Posted** should both be 0, and any row that doesn't match shows in red. Compare its store totals with the eShopaid day-end report.
3. Check that each store's **walk-in customer balance is zero**. A fully paid retail bill and its returns always net to zero.

### 7. Fixing failed documents

Open the failed log, read the **Error**, fix the cause, and click **Retry**.

Failed documents from the last few days (the *Lookback Days* setting) are also retried automatically on each hourly run. Older failed documents are not pulled again, so retry those yourself with the **Retry** button, or with **Sync Date Range** for their dates.

| Error message | Cause | Fix |
|---|---|---|
| Store … is not mapped | A new store, or a store code missing from the settings | Add the store in **Wondersoft Settings > Stores** |
| Payment mode … is not mapped | A new payment mode in eShopaid | Add it in **Wondersoft Settings > Payment Modes** |
| No Customer has eShopaid code … | The customer is missing and auto-create is off | Create the customer with that **eShopaid Customer Code**, or tick *Create Missing Customers and Suppliers* |
| No Supplier has eShopaid code … | Same, for suppliers | Create the supplier with that **eShopaid Supplier Code** |
| Store … has no walk-in customer | The store row has no walk-in customer | Set it in the store row |
| Set … in Wondersoft Settings | A required setting is empty | Fill it in |
| Grand total … does not match eShopaid total … | An unusual bill whose amounts don't add up | Check the payload against eShopaid, and contact support with the DocNumber |
| Fiscal year / period closed messages | The bill's date is in a closed period | Reopen the period or post an adjustment, then Retry |

### 8. How documents look in ERPNext

**Finding the eShopaid bill.** Every invoice created by the integration shows the **eShopaid DocNumber** and **eShopaid WSDN**, and its *Remarks* contain the eShopaid bill number. You can search invoices by DocNumber.

**Retail bill (paid).** A POS Sales Invoice on the store's walk-in customer, with one payment row per mode (Cash, Card…). Outstanding = 0.

**Retail bill with credit.** Posted on the customer from the bill. The paid part shows as payments, and the credit part stays outstanding on that customer.

**B2B bill from the warehouse.** A normal Sales Invoice on the customer, fully outstanding. Payments are received in ERPNext as usual, with a Payment Entry.

**Sales return.** A Credit Note with the refund as a negative payment. It is linked to the original invoice (*Return Against*) when the original was synced, and it is the first return against that bill. Otherwise it is a standalone credit note, and the original bill's number is kept in **eShopaid Original DocNumber**.

**Purchase (GRN).** A Purchase Invoice on the supplier, with the supplier's invoice number in *Supplier Invoice No*.

**Purchase return.** A Debit Note on the supplier. eShopaid does not currently send the original GRN reference, so purchase returns are standalone debit notes.

**Cancelled bill.** When a bill is cancelled in eShopaid, its ERPNext Sales Invoice is cancelled automatically. If the invoice already has a payment allocated against it, the cancellation fails and shows in the Sync Log. Unlink the payment, then Retry.

**Transport charges.** Charges such as transport are included in the sales amount. eShopaid sends them without VAT, and VAT is always taken exactly as eShopaid calculated it.

### 9. Things not to do

- **Do not edit or amend** synced invoices. Correct the bill in eShopaid instead, or make a separate adjustment in ERPNext.
- **Do not cancel** a synced invoice by hand unless it was also cancelled in eShopaid. The integration will not post it again, because its log is already *Synced*.
- **Do not change the Sales Item or Purchase Item to a stock item.**
- **Do not change the Company** in the settings after go-live.

### 10. Frequently asked questions

**A bill is in eShopaid but not in ERPNext.**
Check the Sync Log for its DocNumber. If there is no log, the sync has not reached that date yet. Click **Sync Now**, or use **Sync Date Range** for that day. If the log is *Failed*, see section 7.

**I need to bring in an older period.**
Use **Sync Date Range**. Documents already posted are skipped, so running a period twice is safe.

**A new store has opened.**
Create its cost centre and walk-in customer, then add a row in **Wondersoft Settings > Stores**. Bills that failed in the last few days post on the next run. For older ones, click **Retry** or use **Sync Date Range**.

**A customer or supplier was not updated.**
Customer and supplier errors are recorded in ERPNext's **Error Log**, titled "Wondersoft sync: Customer …" or "Wondersoft sync: Supplier …". They are not in the Sync Log.

**The sync stopped running.**
Check **Last Run** in Sync Status. If it is old, check that **Enabled** is ticked, click **Test Connection**, and ask your system administrator to confirm the scheduler is running. Connection errors are also recorded in ERPNext's **Error Log**, titled "Wondersoft sync: …".

**Why does a walk-in customer have a balance?**
A retail bill was posted with less paid than its total. This usually means a payment mode mapped as *Credit*, or a bill that had no customer code. Open the invoice, check its payments against eShopaid, and correct it.
