# Rubric Import Contract v1

The rubric import wizard accepts UTF-8 encoded JSON documents conforming to
`schemas/rubric-v1.json`, with schema versions 1.0 and 1.1.

The document must contain `schema_version` with the value `1.0`, a rubric name,
and at least one criterion. It may contain a separate human-managed `version`,
which defaults to `1.0`. A criterion has a unique machine identifier, a name, a
positive weight, and a mode.

Version 1.1 uses an object for `evaluation_scope`, a list of strings for
`notes`, and requires `total_weight` to match the sum of criterion weights.
Version 1.0 remains supported with text metadata and an optional `total_weight`.
The imported rubric's total weight is always computed from its criteria.

Version 1.1 supports linked replenishment and purchase receipts, hierarchical
warehouse locations, putaway rules, completed stock moves, serial deliveries
and receipts, supplier offers, purchase returns, FIFO/FEFO configuration, lot
receipt order, delivery lot splits, FEFO dates, and the W42 service/project
practice. W42 checks validate the employee cost, service policy, sale/project/
task links, timesheet billing, invoice totals, project task completion, analytic
allocation of repair revenue and material purchases, and calculated profitability.
Composite verifiers require company-scoped data.

Manual criteria do not contain a verifier. They are created as results requiring
instructor review.

Automatic criteria use one of these verifier types:

- `record_exists`: passes when a company-scoped search returns one record.
- `record_count`: passes when a company-scoped search returns at least `minimum`
  records.
- `field_equals`: passes when one company-scoped record returned by `domain` has
  the configured `field` equal to `value`.
- These three types accept an optional `name_tolerant_fields` list. Each path
  must appear in a text `=` condition of `domain`; those conditions then compare
  names ignoring case, accents, punctuation and spacing, and tolerate small
  typos (one edit for names under 12 characters, two for longer ones; names
  under 6 characters must match exactly).
- `manufacturing_practice`: manufacturing (MRP) practice checks selected by
  `check`: `product_setup` (storable product with a Manufacture route, optional
  `tracking`, components as goods with optional per-component `tracking`), `bom`
  (components with `qty` per finished unit in `uom`, an XML id defaulting to
  `uom.product_uom_unit`; units are converted only within the same reference
  unit), `replenishment` (each component has a vendor and a reorder rule),
  `suppliers` (each component has a vendor matching `vendor_country` or
  `vendor_name_hint`), `orderpoints` (each component has a rule with exact
  `min`/`max`), `purchases` (each component has a confirmed, received purchase;
  `purchase_origin: "replenishment"` requires it to come from a reorder rule or
  the replenishment report), `production` (a done order filtered by `source`
  any/orderpoint/manual and `quantity`, optionally `consume_bom` and
  `workorders` that must all be done), `traceability` (every done order of the
  product has serials for its finished units and tracked components),
  `delivery_split` (a confirmed sale of `quantity` delivered in at least two done
  deliveries, the first partial, with a backorder), `single_invoice` (exactly one
  posted invoice for the `quantity`, created after the last delivery) and
  `workcenter_operations` (the BOM has the named `operations` on distinct work
  centers). Product and component names tolerate typos and short suffixes.
- `accounting_practice`: accounting practice checks (W45) selected by `check`.
  `since` (a `YYYY-MM-DD` date) limits transactional checks to records created
  from that day, and `minimum` (default 1) sets how many matches are required.
  Checks: `payment_modes` (every item of `modes` — any of `name`, `method` such
  as `sepa_direct_debit`/`sepa_credit_transfer`, `payment_type` — matches a
  payment mode; names tolerate typos), `company_bank_account` (the company
  partner has the `iban`, ignoring spaces and tolerating small typos),
  `mandates` (valid mandates of customers other than the company),
  `customer_payment_mode` (customers with a valid mandate use a SEPA direct debit
  mode), `payment_term` (a term with exactly the percent/days `term_lines` is set
  on a customer or used on a posted customer invoice), `sale_invoices` (posted
  customer invoices from sale orders with a direct debit mode or for a mandated
  customer), `debit_order` (an inbound SEPA direct debit payment order with
  lines), `registered_payments` (inbound payments outside payment orders,
  reconciled with invoices), `bank_statement` (reconciled positive statement
  lines); both only count once the company has a payment mode created since
  `since`, so payments from other assignments are not scored, `vendor_payment_mode` and `vendor_bank_accounts` (vendors with purchase
  orders using a SEPA credit transfer mode, with bank accounts),
  `grouped_vendor_bill` (a posted vendor bill from two or more purchase orders),
  `payment_order` (an outbound SEPA credit transfer payment order with lines;
  `require_file` also requires the generated file), `payroll_entry` (a posted
  entry containing every `lines` item: exact `account` code with its `debit` or
  `credit`), `payroll_payments` (each `payments` item is debited on its account
  against a bank/cash account) and `mod303` (a calculated, done or posted AEAT 303
  report). The checks that read mandates, payment modes, payment orders or the
  303 model require the corresponding OCA/l10n-spain modules installed.
- `employee_timesheet_access`: passes when an active employee linked to a user
  has logged hours (greater than zero) on a project timesheet.
- `service_project_practice`: validates one of `fixed_price`, `hourly`, or
  `mixed_services`; its `check` selects the associated execution/invoice/task
  check. Hourly checks also require `product_name` and `project_name` to identify
  the service product and its project.
- `repair_project_profitability`: validates the repair's `invoice`, `tasks`, or
  `purchase` check, or calculates profitability as untaxed revenue minus labor
  and analytically allocated purchase costs. Its `check` identifies which
  result criterion receives the automatic score.
- `sales_pricelist_practice`: validates the W40 III product setup, fixed baseline
  prices, inherited discount rules, customer assignment, confirmed order lines,
  and quantity-based mouse promotion. Its `check` selects `products`,
  `default_prices`, `default_order`, `discount_rules`, `discount_order`,
  `discount_customer`, `priority_order`, `volume_rule`, or `volume_order`.

Dates in the W42 instructions are checked against the requested scheduled date,
not against the current date. The rubric does not infer a rate for practices 1
and 2; it checks that the fixed-price invoice matches its confirmed sale line or
that the hourly invoice equals invoiced hours times the configured sale rate.

Every automatic verifier must provide a model containing a `company_id` field.
The import wizard checks model and field availability in the active Odoo
database. Domains are lists of three-value conditions: `[field, operator, value]`.
Allowed operators are `=`, `!=`, `>`, `>=`, `<`, `<=`, `in`, and `not in`.

Product-based composite verifiers (`workflow_linked`, `putaway_rule`,
`stock_move_destination`, `supplier_offer`, `linked_purchase_receipt`,
`service_project_practice`, and `sales_pricelist_practice`) may optionally define
`product_aliases`, an object keyed by canonical product names with lists of
accepted names. When present, matching ignores case, accents, whitespace, and
punctuation, tries exact normalized names before aliases, and accepts a
canonical name or alias followed by a model suffix (for example,
`Portátil MSI Titan 18 HX AI`). Without this field, legacy exact-name matching
is unchanged. If aliases match multiple product templates, the result is sent
for instructor review instead of selecting an arbitrary record.

The evaluator always appends `company_id = evaluated_company` to the supplied
domain. To exclude company partner records from a `res.partner` criterion, use
`["ref_company_ids", "=", false]`. Imported criteria cannot execute Python, SQL,
formulas, or arbitrary Odoo domains with logical operators.

An import creates a draft rubric. A Practice Grading Manager must approve it
before it can be used in a grading run.