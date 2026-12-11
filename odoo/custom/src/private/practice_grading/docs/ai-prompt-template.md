# Prompt Template for External AI

Read the supplied Odoo practice and create a grading rubric as JSON.

Return JSON only. It must conform exactly to the attached `rubric-v1.json`
contract and set `schema_version` to `1.1`. Do not include markdown, comments,
SQL, Python, XML, formulas, additional properties, or logical domain operators.
Use an `evaluation_scope` object with the assigned student company, the current
student database, and `exclude_demo_data`; `notes` must be a list of strings.
`total_weight` is required and must equal the sum of all criterion weights.

Use the safest applicable verifier from the contract. Every automatic criterion
must be company-scoped. For practices involving projects, sale services,
timesheets, or profitability, prefer the dedicated composite verifiers over
independent record-existence checks. W42 rubrics must contain no manual criteria;
use the W42 composite verifiers and their supported checks to grade each
requirement automatically.
For the W40 III tariffs practice, use `sales_pricelist_practice` and its
supported checks for product setup, pricing rules, customer assignment, and
confirmed sales orders.
When a practice permits product-name variants, include a `product_aliases`
object keyed by canonical product names. Omit it when the rubric requires exact
name matching.

Do not claim that a fiscal position is correct solely because it is assigned. If
the practice does not specify a country/VAT scenario and the expected fiscal
position, produce a manual criterion for that requirement.