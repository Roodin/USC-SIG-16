# See LICENSE file for full copyright and licensing details.

import base64
import hashlib
import json
import math

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


ALLOWED_DOMAIN_OPERATORS = {
    "=",
    "!=",
    ">",
    ">=",
    "<",
    "<=",
    "in",
    "not in",
}
VERIFIER_TYPES = {
    "record_exists",
    "record_count",
    "field_equals",
    "workflow_linked",
    "hierarchical_locations",
    "putaway_rule",
    "stock_move_destination",
    "serial_receipt",
    "serial_delivery",
    "supplier_offer",
    "linked_purchase_receipt",
    "linked_return",
    "return_same_serial",
    "product_removal_configuration",
    "sequenced_lot_receipts",
    "lot_delivery_split",
    "fefo_receipts_and_dates",
    "employee_timesheet_access",
    "service_project_practice",
    "repair_project_profitability",
    "sales_pricelist_practice",
    "manufacturing_practice",
    "accounting_practice",
}
# Required configuration keys per accounting check. The OCA banking modules
# (mandates, payment orders) and the Spanish AEAT 303 model are optional
# dependencies: the rubric import checks that their models are installed.
ACCOUNTING_CHECKS = {
    "payment_modes": {"modes"},
    "company_bank_account": {"iban"},
    "mandates": set(),
    "customer_payment_mode": set(),
    "payment_term": {"term_lines"},
    "sale_invoices": set(),
    "debit_order": set(),
    "registered_payments": set(),
    "bank_statement": set(),
    "vendor_payment_mode": set(),
    "vendor_bank_accounts": set(),
    "grouped_vendor_bill": set(),
    "payment_order": set(),
    "payroll_entry": {"lines"},
    "payroll_payments": {"payments"},
    "mod303": set(),
}
ACCOUNTING_MODELS = {
    "mandates": ("account.banking.mandate",),
    "customer_payment_mode": ("account.banking.mandate", "account.payment.mode"),
    "sale_invoices": ("account.banking.mandate", "account.payment.mode"),
    "payment_modes": ("account.payment.mode",),
    "vendor_payment_mode": ("account.payment.mode",),
    "vendor_bank_accounts": ("account.payment.mode",),
    "debit_order": ("account.payment.order",),
    "payment_order": ("account.payment.order",),
    "registered_payments": ("account.payment.mode",),
    "bank_statement": ("account.payment.mode",),
    "mod303": ("l10n.es.aeat.mod303.report",),
}
MANUFACTURING_CHECKS = {
    "product_setup": {"product", "components"},
    "bom": {"product", "components"},
    "replenishment": {"components"},
    "suppliers": {"components"},
    "orderpoints": {"components"},
    "purchases": {"components"},
    "production": {"product"},
    "traceability": {"product"},
    "delivery_split": {"product", "quantity"},
    "single_invoice": {"product", "quantity"},
    "workcenter_operations": {"product", "operations"},
}
VERIFIER_FIELDS = {
    "record_exists": ({"model", "domain", "name_tolerant_fields"}, {"model", "domain"}),
    "record_count": (
        {"model", "domain", "minimum", "name_tolerant_fields"},
        {"model", "domain"},
    ),
    "field_equals": (
        {"model", "domain", "field", "value", "name_tolerant_fields"},
        {"model", "domain", "field", "value"},
    ),
    "workflow_linked": (
        {"workflow", "product_name", "product_code", "product_aliases", "required_purchase_state", "purchase_origin"},
        {"workflow"},
    ),
    "hierarchical_locations": (
        {
            "parent_kind", "usage", "pasillos", "estanterias", "columnas",
            "alturas", "expected_leaf_count", "expected_tree",
            "minimum_leaf_matches",
        },
        {"parent_kind", "usage"},
    ),
    "putaway_rule": (
        {"product_name", "product_code", "product_aliases", "target_path"},
        {"target_path"},
    ),
    "stock_move_destination": (
        {"product_name", "product_code", "product_aliases", "quantity", "destination_path", "state", "picking_type"},
        {"quantity", "destination_path", "state", "picking_type"},
    ),
    "serial_receipt": (
        {"product_code", "minimum_serials", "unique", "state", "destination_path"},
        {"product_code", "minimum_serials", "unique", "state", "destination_path"},
    ),
    "serial_delivery": (
        {"product_code", "quantity", "require_distinct", "require_related_sale"},
        {"product_code", "quantity", "require_distinct", "require_related_sale"},
    ),
    "supplier_offer": (
        {"product_name", "product_code", "product_aliases", "vendor_ref", "price", "min_qty", "delay"},
        {"vendor_ref", "price", "min_qty", "delay"},
    ),
    "linked_purchase_receipt": (
        {"product_name", "product_code", "product_aliases", "vendor_ref", "qty", "unit_price", "receipt_state"},
        {"vendor_ref", "qty", "unit_price", "receipt_state"},
    ),
    "linked_return": (
        {"product_code", "quantity", "state", "original_sale_qty"},
        {"product_code", "quantity", "state", "original_sale_qty"},
    ),
    "return_same_serial": (
        {"product_code", "returned_quantity", "must_match_original_delivery", "internal_destination"},
        {"product_code", "returned_quantity", "must_match_original_delivery", "internal_destination"},
    ),
    "product_removal_configuration": (
        {"product_code", "tracking", "removal_strategy", "expiration_enabled"},
        {"product_code", "tracking", "removal_strategy"},
    ),
    "sequenced_lot_receipts": (
        {"product_code", "lots"},
        {"product_code", "lots"},
    ),
    "lot_delivery_split": (
        {"product_code", "qty_total", "lot_quantities", "require_related_sale", "state"},
        {"product_code", "qty_total", "lot_quantities", "require_related_sale", "state"},
    ),
    "fefo_receipts_and_dates": (
        {"product_code", "lots", "date_order", "arrival_order", "removal_dates_must_be_future"},
        {"product_code", "lots", "date_order", "arrival_order", "removal_dates_must_be_future"},
    ),
    "employee_timesheet_access": (set(), set()),
    "service_project_practice": (
        {"practice", "check", "product_name", "product_aliases", "project_name"},
        {"practice", "check"},
    ),
    "repair_project_profitability": ({"check"}, {"check"}),
    "sales_pricelist_practice": ({"check", "product_aliases"}, {"check"}),
    "manufacturing_practice": (
        {
            "check", "product", "components", "tracking", "vendor_country",
            "vendor_name_hint", "purchase_origin", "source", "quantity",
            "consume_bom", "workorders", "operations",
        },
        {"check"},
    ),
    "accounting_practice": (
        {
            "check", "since", "modes", "iban", "term_lines", "require_file",
            "minimum", "lines", "payments",
        },
        {"check"},
    ),
}


class PracticeRubric(models.Model):
    _name = "practice.rubric"
    _description = "Practice Grading Rubric"
    _order = "name, version desc, id desc"

    name = fields.Char(required=True)
    version = fields.Char(required=True, default="1.0")
    description = fields.Text()
    evaluation_scope = fields.Json()
    notes = fields.Json()
    schema_version = fields.Char(required=True, default="1.0", readonly=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("approved", "Approved"),
            ("archived", "Archived"),
        ],
        default="draft",
        required=True,
        readonly=True,
    )
    pass_score = fields.Float(default=0.0)
    criterion_ids = fields.One2many(
        "practice.rubric.criterion", "rubric_id", string="Criteria"
    )
    total_weight = fields.Float(compute="_compute_total_weight", store=True)
    source_filename = fields.Char(readonly=True)
    source_checksum = fields.Char(readonly=True)
    source_file = fields.Binary(attachment=True, readonly=True)

    @api.depends("criterion_ids.weight")
    def _compute_total_weight(self):
        for rubric in self:
            rubric.total_weight = sum(rubric.criterion_ids.mapped("weight"))

    @api.constrains("pass_score", "total_weight")
    def _check_scores(self):
        for rubric in self:
            if rubric.pass_score < 0:
                raise ValidationError(_("The pass score cannot be negative."))
            if rubric.pass_score > rubric.total_weight:
                raise ValidationError(
                    _("The pass score cannot exceed the total criterion weight.")
                )

    def action_approve(self):
        for rubric in self:
            if not rubric.criterion_ids:
                raise ValidationError(_("A rubric requires at least one criterion."))
            rubric._check_scores()
            rubric.with_context(practice_grading_state_action=True).state = "approved"

    def action_archive(self):
        self.with_context(practice_grading_state_action=True).write({"state": "archived"})

    def write(self, values):
        protected_values = set(values) - {"state"}
        if protected_values and any(rubric.state != "draft" for rubric in self):
            raise UserError(_("Only draft rubrics can be modified."))
        if "state" in values and not self.env.context.get("practice_grading_state_action"):
            raise UserError(_("Use the available actions to change a rubric state."))
        return super().write(values)

    @api.model
    def validate_import_payload(self, payload):
        if not isinstance(payload, dict):
            raise ValidationError(_("The rubric file must contain a JSON object."))
        allowed_keys = {
            "schema_version",
            "name",
            "version",
            "description",
            "evaluation_scope",
            "notes",
            "pass_score",
            "total_weight",
            "criteria",
        }
        unexpected_keys = set(payload) - allowed_keys
        if unexpected_keys:
            raise ValidationError(
                _("Unsupported rubric fields: %s") % ", ".join(sorted(unexpected_keys))
            )
        schema_version = payload.get("schema_version")
        if schema_version not in {"1.0", "1.1"}:
            raise ValidationError(_("Only rubric schema versions 1.0 and 1.1 are supported."))
        if not isinstance(payload.get("name"), str) or not payload["name"].strip():
            raise ValidationError(_("The rubric name is required."))
        version = payload.get("version", "1.0")
        if not isinstance(version, str) or not version.strip():
            raise ValidationError(_("The rubric version must be a non-empty string."))
        criteria = payload.get("criteria")
        if not isinstance(criteria, list) or not criteria:
            raise ValidationError(_("The rubric must include at least one criterion."))
        criterion_ids = set()
        total_weight = 0.0
        for criterion in criteria:
            self._validate_criterion_payload(criterion, criterion_ids)
            total_weight += criterion["weight"]
        declared_total_weight = payload.get("total_weight")
        if schema_version == "1.1" and declared_total_weight is None:
            raise ValidationError(_("Rubric schema 1.1 requires total_weight."))
        if declared_total_weight is not None:
            if (
                not isinstance(declared_total_weight, (int, float))
                or isinstance(declared_total_weight, bool)
                or not math.isclose(declared_total_weight, total_weight, rel_tol=1e-9)
            ):
                raise ValidationError(
                    _("The total weight must match the sum of criterion weights.")
                )
        evaluation_scope = payload.get("evaluation_scope")
        if schema_version == "1.1":
            self._validate_evaluation_scope(evaluation_scope)
            notes = payload.get("notes", [])
            if not isinstance(notes, list) or any(not isinstance(note, str) for note in notes):
                raise ValidationError(_("Schema 1.1 notes must be a list of strings."))
        else:
            for field_name in ("evaluation_scope", "notes"):
                value = payload.get(field_name)
                if value is not None and not isinstance(value, str):
                    raise ValidationError(
                        _("The %(field)s field must be a string.") % {"field": field_name}
                    )
        pass_score = payload.get("pass_score", 0.0)
        if not isinstance(pass_score, (int, float)) or isinstance(pass_score, bool):
            raise ValidationError(_("The pass score must be a number."))
        if pass_score < 0 or pass_score > total_weight:
            raise ValidationError(
                _("The pass score must be between zero and the total criterion weight.")
            )

    @api.model
    def _validate_criterion_payload(self, criterion, criterion_ids):
        if not isinstance(criterion, dict):
            raise ValidationError(_("Each criterion must be a JSON object."))
        allowed_keys = {"id", "name", "description", "weight", "mode", "verifier"}
        unexpected_keys = set(criterion) - allowed_keys
        if unexpected_keys:
            raise ValidationError(
                _("Unsupported criterion fields: %s")
                % ", ".join(sorted(unexpected_keys))
            )
        identifier = criterion.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ValidationError(_("Each criterion requires an identifier."))
        if identifier in criterion_ids:
            raise ValidationError(_("Criterion identifiers must be unique."))
        criterion_ids.add(identifier)
        if not isinstance(criterion.get("name"), str) or not criterion["name"].strip():
            raise ValidationError(_("Each criterion requires a name."))
        weight = criterion.get("weight")
        if not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight <= 0:
            raise ValidationError(_("Each criterion weight must be greater than zero."))
        mode = criterion.get("mode")
        if mode not in {"automatic", "manual"}:
            raise ValidationError(_("The criterion mode must be automatic or manual."))
        verifier = criterion.get("verifier")
        if mode == "automatic":
            self._validate_verifier_payload(verifier)
        elif verifier is not None:
            raise ValidationError(_("Manual criteria cannot define a verifier."))

    @api.model
    def _validate_verifier_payload(self, verifier):
        if not isinstance(verifier, dict):
            raise ValidationError(_("Automatic criteria require a verifier object."))
        verifier_type = verifier.get("type")
        if verifier_type not in VERIFIER_TYPES:
            raise ValidationError(_("The verifier type is not supported."))
        allowed_fields, required_fields = VERIFIER_FIELDS[verifier_type]
        if verifier_type == "hierarchical_locations":
            legacy_fields = {
                "pasillos", "estanterias", "columnas", "alturas", "expected_leaf_count"
            }
            generic_fields = {"expected_tree", "minimum_leaf_matches"}
            if "expected_tree" in verifier:
                required_fields = {"parent_kind", "usage"} | generic_fields
                if legacy_fields.intersection(verifier):
                    raise ValidationError(
                        _("Use either expected_tree or the legacy hierarchy fields, not both.")
                    )
            else:
                required_fields = {"parent_kind", "usage"} | legacy_fields
                if generic_fields.intersection(verifier):
                    raise ValidationError(
                        _("expected_tree and minimum_leaf_matches must be provided together.")
                    )
        unexpected_fields = set(verifier) - (allowed_fields | {"type"})
        missing_fields = required_fields - set(verifier)
        if unexpected_fields:
            raise ValidationError(
                _("Unsupported verifier fields: %s")
                % ", ".join(sorted(unexpected_fields))
            )
        if missing_fields:
            raise ValidationError(
                _("Missing verifier fields: %s") % ", ".join(sorted(missing_fields))
            )
        if verifier_type in {"record_exists", "record_count", "field_equals"}:
            model_name = verifier.get("model")
            if not isinstance(model_name, str) or model_name not in self.env:
                raise ValidationError(_("The verifier model is not available."))
            model = self.env[model_name]
            if not self._has_company_scope(model):
                raise ValidationError(
                    _("Automatic verifier models must be company-scoped.")
                )
            self._validate_domain(verifier.get("domain"), model)
            self._validate_name_tolerant_fields(verifier)
            if verifier_type == "field_equals":
                self._validate_field_path(verifier["field"], model)
        if verifier_type == "record_count":
            minimum = verifier.get("minimum", 1)
            if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 1:
                raise ValidationError(_("The minimum record count must be a positive integer."))
        self._validate_composite_verifier(verifier_type, verifier)

    @api.model
    def _has_company_scope(self, model):
        return any(
            self._field_from_path(path, model)
            for path in ("company_id", "product_id.company_id", "product_tmpl_id.company_id")
        )

    @api.model
    def _field_from_path(self, path, model):
        current_model = model
        field = None
        parts = path.split(".")
        for index, part in enumerate(parts):
            field = current_model._fields.get(part)
            if not field:
                return None
            if index < len(parts) - 1:
                if not field.relational:
                    return None
                current_model = self.env[field.comodel_name]
        return field

    @api.model
    def _validate_field_path(self, field_path, model):
        if not isinstance(field_path, str) or not self._field_from_path(field_path, model):
            raise ValidationError(
                _("The field '%(field)s' is not available on model '%(model)s'.")
                % {"field": field_path, "model": model._name}
            )

    @api.model
    def _validate_evaluation_scope(self, scope):
        expected = {
            "company": "assigned_student_company",
            "records": "student_database",
        }
        if not isinstance(scope, dict):
            raise ValidationError(_("Schema 1.1 evaluation_scope must be an object."))
        if set(scope) != {"company", "records", "exclude_demo_data"}:
            raise ValidationError(_("The schema 1.1 evaluation_scope fields are invalid."))
        if any(scope.get(key) != value for key, value in expected.items()):
            raise ValidationError(_("The evaluation scope must use the assigned student company and database."))
        if not isinstance(scope.get("exclude_demo_data"), bool):
            raise ValidationError(_("exclude_demo_data must be a boolean."))

    @api.model
    def _validate_composite_verifier(self, verifier_type, verifier):
        def require_product_selector():
            if bool(verifier.get("product_name")) == bool(verifier.get("product_code")):
                raise ValidationError(_("Specify exactly one of product_name or product_code."))

        def require_positive_number(key):
            value = verifier.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ValidationError(_("The %(field)s field must be a positive number.") % {"field": key})

        if "product_aliases" in verifier:
            self._validate_product_aliases(verifier_type, verifier)

        if verifier_type == "workflow_linked":
            require_product_selector()
            if verifier["workflow"] not in {"replenishment_purchase", "purchase_receipt_done"}:
                raise ValidationError(_("The linked workflow is not supported."))
            states = verifier.get("required_purchase_state")
            if states is not None and (
                not isinstance(states, list)
                or not states
                or any(state not in {"purchase", "done"} for state in states)
            ):
                raise ValidationError(_("required_purchase_state contains an unsupported state."))
            if verifier.get("purchase_origin") not in {None, "replenishment"}:
                raise ValidationError(_("The purchase origin is not supported."))
        elif verifier_type == "hierarchical_locations":
            if verifier["parent_kind"] != "warehouse_stock" or verifier["usage"] != "internal":
                raise ValidationError(_("Only internal warehouse stock locations are supported."))
            if "expected_tree" in verifier:
                leaf_paths = []

                def visit(branch, parent_path=()):
                    for name, children in branch.items():
                        if not isinstance(name, str) or not name or "/" in name:
                            raise ValidationError(_("Location tree nodes must have valid names."))
                        path = parent_path + (name,)
                        if children is True:
                            leaf_paths.append(path)
                        elif isinstance(children, dict) and children:
                            visit(children, path)
                        else:
                            raise ValidationError(_("Location tree leaves must be true."))

                tree = verifier["expected_tree"]
                if not isinstance(tree, dict) or not tree:
                    raise ValidationError(_("expected_tree must be a non-empty object."))
                visit(tree)
                minimum = verifier["minimum_leaf_matches"]
                if (
                    not isinstance(minimum, int)
                    or isinstance(minimum, bool)
                    or not 1 <= minimum <= len(leaf_paths)
                ):
                    raise ValidationError(
                        _("minimum_leaf_matches must be between 1 and the number of expected leaves.")
                    )
            else:
                for key in ("pasillos", "estanterias", "columnas", "alturas"):
                    values = verifier[key]
                    if not isinstance(values, list) or not values or any(not isinstance(value, str) for value in values):
                        raise ValidationError(_("%(field)s must be a non-empty list of names.") % {"field": key})
                require_positive_number("expected_leaf_count")
        elif verifier_type == "putaway_rule":
            if bool(verifier.get("product_name")) == bool(verifier.get("product_code")):
                raise ValidationError(_("Specify exactly one product_name or product_code."))
            self._validate_location_path(verifier["target_path"])
        elif verifier_type == "stock_move_destination":
            require_product_selector()
            require_positive_number("quantity")
            self._validate_location_path(verifier["destination_path"])
            if verifier["state"] != "done" or verifier["picking_type"] not in {"incoming", "outgoing", "internal"}:
                raise ValidationError(_("The stock move state or picking type is not supported."))
        elif verifier_type == "serial_receipt":
            require_positive_number("minimum_serials")
            if verifier["state"] != "done" or verifier["unique"] is not True:
                raise ValidationError(_("Serial receipts must be done and require unique serials."))
            self._validate_location_path(verifier["destination_path"])
        elif verifier_type == "serial_delivery":
            require_positive_number("quantity")
            if not isinstance(verifier["require_distinct"], bool) or not isinstance(verifier["require_related_sale"], bool):
                raise ValidationError(_("Serial delivery flags must be booleans."))
        elif verifier_type == "supplier_offer":
            require_product_selector()
            require_positive_number("price")
            require_positive_number("min_qty")
            require_positive_number("delay")
        elif verifier_type == "linked_purchase_receipt":
            require_product_selector()
            require_positive_number("qty")
            require_positive_number("unit_price")
            if verifier["receipt_state"] != "done":
                raise ValidationError(_("Linked purchase receipts must be done."))
        elif verifier_type == "linked_return":
            require_positive_number("quantity")
            require_positive_number("original_sale_qty")
            if verifier["state"] != "done":
                raise ValidationError(_("Linked returns must be done."))
        elif verifier_type == "return_same_serial":
            require_positive_number("returned_quantity")
            if verifier["must_match_original_delivery"] is not True or verifier["internal_destination"] is not True:
                raise ValidationError(_("Returned serials must match a delivery and return internally."))
        elif verifier_type == "product_removal_configuration":
            if verifier["tracking"] not in {"lot", "serial"} or verifier["removal_strategy"] not in {"fifo", "fefo"}:
                raise ValidationError(_("The tracking or removal strategy is not supported."))
            if "expiration_enabled" in verifier and not isinstance(verifier["expiration_enabled"], bool):
                raise ValidationError(_("expiration_enabled must be a boolean."))
        elif verifier_type in {"sequenced_lot_receipts", "fefo_receipts_and_dates"}:
            lots = verifier["lots"]
            if not isinstance(lots, list) or not lots:
                raise ValidationError(_("At least one lot receipt must be specified."))
            names = set()
            for lot in lots:
                if (
                    not isinstance(lot, dict)
                    or set(lot) != {"name", "qty"}
                    or not isinstance(lot["name"], str)
                    or not lot["name"]
                    or lot["name"] in names
                    or not isinstance(lot["qty"], (int, float))
                    or isinstance(lot["qty"], bool)
                    or lot["qty"] <= 0
                ):
                    raise ValidationError(_("Each lot receipt requires a unique name and positive quantity."))
                names.add(lot["name"])
            if verifier_type == "fefo_receipts_and_dates":
                if verifier["date_order"] != "B_before_A" or verifier["arrival_order"] != "A_before_B":
                    raise ValidationError(_("The FEFO date and arrival order are not supported."))
                if verifier["removal_dates_must_be_future"] is not True:
                    raise ValidationError(_("FEFO removal dates must be required to be in the future."))
        elif verifier_type == "lot_delivery_split":
            require_positive_number("qty_total")
            lot_quantities = verifier["lot_quantities"]
            if (
                not isinstance(lot_quantities, dict)
                or not lot_quantities
                or any(not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0 for value in lot_quantities.values())
                or not math.isclose(sum(lot_quantities.values()), verifier["qty_total"], rel_tol=1e-9)
            ):
                raise ValidationError(_("Lot quantities must be positive and sum to qty_total."))
            if verifier["require_related_sale"] is not True or verifier["state"] != "done":
                raise ValidationError(_("Lot deliveries must be done and linked to a sale."))
        elif verifier_type == "service_project_practice":
            valid_checks = {
                "fixed_price": {"execution", "invoice"},
                "hourly": {"execution", "invoice"},
                "mixed_services": {"tasks", "invoicing"},
            }
            if verifier["practice"] not in valid_checks or verifier["check"] not in valid_checks.get(verifier["practice"], set()):
                raise ValidationError(_("The service/project practice is not supported."))
            if verifier["practice"] == "hourly" and (
                not verifier.get("product_name") or not verifier.get("project_name")
            ):
                raise ValidationError(
                    _("Hourly service practices require product_name and project_name.")
                )
        elif verifier_type == "repair_project_profitability":
            if verifier["check"] not in {"invoice", "tasks", "purchase", "profitability"}:
                raise ValidationError(_("The repair profitability check is not supported."))
        elif verifier_type == "manufacturing_practice":
            self._validate_manufacturing_verifier(verifier)
        elif verifier_type == "accounting_practice":
            self._validate_accounting_verifier(verifier)
        elif verifier_type == "sales_pricelist_practice":
            if verifier["check"] not in {
                "products",
                "default_prices",
                "default_order",
                "discount_rules",
                "discount_customer",
                "discount_order",
                "priority_order",
                "volume_rule",
                "volume_order",
            }:
                raise ValidationError(_("The sales/pricelist check is not supported."))

    @api.model
    def _validate_accounting_verifier(self, verifier):
        check = verifier["check"]
        if check not in ACCOUNTING_CHECKS:
            raise ValidationError(_("The accounting check is not supported."))
        missing = ACCOUNTING_CHECKS[check] - set(verifier)
        if missing:
            raise ValidationError(
                _("Missing accounting fields: %s") % ", ".join(sorted(missing))
            )
        for model_name in ACCOUNTING_MODELS.get(check, ()):
            if model_name not in self.env:
                raise ValidationError(
                    _("The accounting check %(check)s requires the model %(model)s.")
                    % {"check": check, "model": model_name}
                )
        since = verifier.get("since")
        if since is not None:
            try:
                fields.Date.to_date(since)
            except (TypeError, ValueError) as error:
                raise ValidationError(_("since must be a date (YYYY-MM-DD).")) from error
        minimum = verifier.get("minimum", 1)
        if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 1:
            raise ValidationError(_("minimum must be a positive integer."))
        if not isinstance(verifier.get("require_file", False), bool):
            raise ValidationError(_("require_file must be a boolean."))
        if "iban" in verifier and (
            not isinstance(verifier["iban"], str) or not verifier["iban"].strip()
        ):
            raise ValidationError(_("iban must be a non-empty string."))
        modes = verifier.get("modes", [])
        if not isinstance(modes, list) or (check == "payment_modes" and not modes):
            raise ValidationError(_("modes must be a non-empty list."))
        for mode in modes:
            if (
                not isinstance(mode, dict)
                or not mode
                or set(mode) - {"name", "method", "payment_type"}
                or any(not isinstance(value, str) or not value for value in mode.values())
                or mode.get("payment_type") not in {None, "inbound", "outbound"}
            ):
                raise ValidationError(
                    _("Each payment mode needs name, method and/or payment_type.")
                )
        term_lines = verifier.get("term_lines", [])
        if not isinstance(term_lines, list) or (check == "payment_term" and not term_lines):
            raise ValidationError(_("term_lines must be a non-empty list."))
        for line in term_lines:
            if (
                not isinstance(line, dict)
                or set(line) != {"percent", "days"}
                or not all(
                    isinstance(line[key], (int, float)) and not isinstance(line[key], bool)
                    for key in line
                )
            ):
                raise ValidationError(_("Each term line needs percent and days."))
        for key in ("lines", "payments"):
            values = verifier.get(key, [])
            if not isinstance(values, list) or (key in ACCOUNTING_CHECKS[check] and not values):
                raise ValidationError(_("%s must be a non-empty list.") % key)
            for value in values:
                amount_keys = {"debit", "credit"} if key == "lines" else {"amount"}
                if (
                    not isinstance(value, dict)
                    or not isinstance(value.get("account"), str)
                    or not value["account"].strip()
                    or set(value) - ({"account"} | amount_keys)
                    or len(set(value) & amount_keys) != 1
                    or not all(
                        isinstance(value[k], (int, float)) and value[k] > 0
                        for k in set(value) & amount_keys
                    )
                ):
                    raise ValidationError(
                        _("Each %s item needs an account and one positive amount.") % key
                    )

    @api.model
    def _validate_manufacturing_verifier(self, verifier):
        check = verifier["check"]
        if check not in MANUFACTURING_CHECKS:
            raise ValidationError(_("The manufacturing check is not supported."))
        missing = MANUFACTURING_CHECKS[check] - set(verifier)
        if missing:
            raise ValidationError(
                _("Missing manufacturing fields: %s") % ", ".join(sorted(missing))
            )
        components = verifier.get("components", [])
        if not isinstance(components, list) or (
            "components" in MANUFACTURING_CHECKS[check] and not components
        ):
            raise ValidationError(_("components must be a non-empty list."))
        component_keys = {"name", "qty", "uom", "tracking", "min", "max"}
        for component in components:
            if (
                not isinstance(component, dict)
                or not isinstance(component.get("name"), str)
                or not component["name"].strip()
                or set(component) - component_keys
            ):
                raise ValidationError(_("Each component needs a name and known keys only."))
            if check == "bom" and not isinstance(component.get("qty"), (int, float)):
                raise ValidationError(_("BOM components require qty."))
            if check == "orderpoints" and not all(
                isinstance(component.get(key), (int, float)) for key in ("min", "max")
            ):
                raise ValidationError(_("Orderpoint components require min and max."))
            if component.get("tracking") not in {None, "none", "serial", "lot"}:
                raise ValidationError(_("Unsupported tracking value."))
        if verifier.get("tracking") not in {None, "none", "serial", "lot"}:
            raise ValidationError(_("Unsupported tracking value."))
        if verifier.get("purchase_origin") not in {None, "any", "replenishment"}:
            raise ValidationError(_("purchase_origin must be any or replenishment."))
        if verifier.get("source") not in {None, "any", "orderpoint", "manual"}:
            raise ValidationError(_("source must be any, orderpoint or manual."))
        for key in ("workorders", "operations"):
            values = verifier.get(key)
            if values is not None and (
                not isinstance(values, list)
                or any(not isinstance(value, str) or not value.strip() for value in values)
            ):
                raise ValidationError(_("%s must be a list of names.") % key)
        if check == "suppliers" and not (
            verifier.get("vendor_country") or verifier.get("vendor_name_hint")
        ):
            raise ValidationError(_("Supplier checks require vendor_country or vendor_name_hint."))
        if "mrp.production" not in self.env:
            raise ValidationError(_("Manufacturing verifiers require the mrp module."))

    @api.model
    def _validate_product_aliases(self, verifier_type, verifier):
        aliases = verifier["product_aliases"]
        if not isinstance(aliases, dict) or not aliases:
            raise ValidationError(_("product_aliases must be a non-empty object."))
        if verifier_type == "sales_pricelist_practice":
            supported_names = {"Televisión", "Portátil MSI", "Ratón", "Teclado"}
        elif verifier_type == "service_project_practice":
            supported_names = {
                "fixed_price": {"Revisiones seguridad móvil importe fijo"},
                "hourly": {verifier.get("product_name")},
                "mixed_services": {
                    "Auditoría inicial",
                    "Sesión práctica para uso seguro del móvil",
                },
            }[verifier["practice"]]
        elif verifier.get("product_name") and not verifier.get("product_code"):
            supported_names = {verifier["product_name"]}
        else:
            raise ValidationError(
                _("product_aliases requires product_name and cannot be used with product_code.")
            )
        if not set(aliases).issubset(supported_names):
            raise ValidationError(
                _("product_aliases keys must match the configured canonical product names.")
            )
        for name, values in aliases.items():
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(values, list)
                or not values
                or any(not isinstance(value, str) or not value.strip() for value in values)
            ):
                raise ValidationError(
                    _("Each product alias must be a non-empty list of names.")
                )

    @api.model
    def _validate_location_path(self, path):
        if not isinstance(path, str) or not path or any(not part for part in path.split("/")):
            raise ValidationError(_("A location path must contain slash-separated names."))

    @api.model
    def _validate_name_tolerant_fields(self, verifier):
        tolerant_fields = verifier.get("name_tolerant_fields")
        if tolerant_fields is None:
            return
        if not isinstance(tolerant_fields, list) or any(
            not isinstance(field_path, str) for field_path in tolerant_fields
        ):
            raise ValidationError(_("name_tolerant_fields must be a list of field paths."))
        text_equalities = {
            condition[0]
            for condition in verifier["domain"]
            if condition[1] == "=" and isinstance(condition[2], str)
        }
        missing = set(tolerant_fields) - text_equalities
        if missing:
            raise ValidationError(
                _("name_tolerant_fields must refer to text '=' conditions: %s")
                % ", ".join(sorted(missing))
            )

    def _validate_domain(self, domain, model):
        if not isinstance(domain, list):
            raise ValidationError(_("The verifier domain must be a list."))
        for condition in domain:
            if not isinstance(condition, list) or len(condition) != 3:
                raise ValidationError(
                    _("Each verifier domain condition must contain three values.")
                )
            field_name, operator, value = condition
            self._validate_field_path(field_name, model)
            if operator not in ALLOWED_DOMAIN_OPERATORS:
                raise ValidationError(_("The domain operator is not supported."))
            if isinstance(value, (dict, tuple)):
                raise ValidationError(_("The domain value must be a JSON value."))


class PracticeRubricCriterion(models.Model):
    _name = "practice.rubric.criterion"
    _description = "Practice Grading Rubric Criterion"
    _order = "rubric_id, sequence, id"

    rubric_id = fields.Many2one(
        "practice.rubric", required=True, ondelete="cascade", index=True
    )
    sequence = fields.Integer(default=10)
    external_id = fields.Char(required=True, readonly=True)
    name = fields.Char(required=True)
    description = fields.Text()
    weight = fields.Float(required=True)
    mode = fields.Selection(
        [("automatic", "Automatic"), ("manual", "Manual")], required=True
    )
    verifier_type = fields.Selection(
        [(value, value.replace("_", " ").title()) for value in sorted(VERIFIER_TYPES)]
    )
    verifier_config = fields.Json()

    _external_id_unique = models.Constraint(
        "UNIQUE (rubric_id, external_id)",
        "A rubric criterion identifier must be unique.",
    )

    @api.model_create_multi
    def create(self, values_list):
        rubric_ids = [values["rubric_id"] for values in values_list if values.get("rubric_id")]
        rubrics = self.env["practice.rubric"].browse(rubric_ids)
        if any(rubric.state != "draft" for rubric in rubrics):
            raise UserError(_("Criteria can only be added to draft rubrics."))
        return super().create(values_list)

    def write(self, values):
        if any(criterion.rubric_id.state != "draft" for criterion in self):
            raise UserError(_("Criteria can only be modified on draft rubrics."))
        return super().write(values)

    def unlink(self):
        if any(criterion.rubric_id.state != "draft" for criterion in self):
            raise UserError(_("Criteria can only be removed from draft rubrics."))
        return super().unlink()

    @api.constrains("weight", "mode", "verifier_type", "verifier_config")
    def _check_criterion(self):
        for criterion in self:
            if criterion.weight <= 0:
                raise ValidationError(_("The criterion weight must be greater than zero."))
            if criterion.mode == "automatic" and not criterion.verifier_type:
                raise ValidationError(_("Automatic criteria require a verifier type."))
            if criterion.mode == "manual" and criterion.verifier_type:
                raise ValidationError(_("Manual criteria cannot define a verifier."))


class PracticeRubricImportWizard(models.TransientModel):
    _name = "practice.rubric.import.wizard"
    _description = "Practice Rubric Import"

    rubric_file = fields.Binary(required=True)
    rubric_filename = fields.Char(required=True)
    preview = fields.Text(readonly=True)
    error_message = fields.Text(readonly=True)

    def _load_payload(self):
        self.ensure_one()
        try:
            raw_content = base64.b64decode(self.rubric_file)
            return json.loads(raw_content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValidationError(_("The file must be valid UTF-8 JSON: %s") % error) from error

    def action_validate(self):
        self.ensure_one()
        try:
            payload = self._load_payload()
            self.env["practice.rubric"].validate_import_payload(payload)
        except ValidationError as error:
            self.write({"preview": False, "error_message": str(error)})
            return self._reopen()
        preview = _("Rubric: %(name)s\nCriteria: %(count)s\nTotal weight: %(weight)s") % {
            "name": payload["name"],
            "count": len(payload["criteria"]),
            "weight": sum(item["weight"] for item in payload["criteria"]),
        }
        self.write({"preview": preview, "error_message": False})
        return self._reopen()

    def action_import(self):
        self.ensure_one()
        payload = self._load_payload()
        rubric_model = self.env["practice.rubric"]
        rubric_model.validate_import_payload(payload)
        raw_content = base64.b64decode(self.rubric_file)
        rubric = rubric_model.create(
            {
                "name": payload["name"].strip(),
                "version": payload.get("version", "1.0").strip(),
                "description": payload.get("description"),
                "evaluation_scope": payload.get("evaluation_scope"),
                "notes": payload.get("notes"),
                "schema_version": payload["schema_version"],
                "source_filename": self.rubric_filename,
                "source_file": self.rubric_file,
                "source_checksum": hashlib.sha256(raw_content).hexdigest(),
            }
        )
        criterion_values = []
        for sequence, criterion in enumerate(payload["criteria"], start=1):
            verifier = criterion.get("verifier") or {}
            criterion_values.append(
                {
                    "rubric_id": rubric.id,
                    "sequence": sequence,
                    "external_id": criterion["id"],
                    "name": criterion["name"],
                    "description": criterion.get("description"),
                    "weight": criterion["weight"],
                    "mode": criterion["mode"],
                    "verifier_type": verifier.get("type"),
                    "verifier_config": verifier or False,
                }
            )
        self.env["practice.rubric.criterion"].create(criterion_values)
        rubric.write({"pass_score": payload.get("pass_score", 0.0)})
        return {
            "type": "ir.actions.act_window",
            "res_model": "practice.rubric",
            "res_id": rubric.id,
            "view_mode": "form",
            "target": "current",
        }

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }