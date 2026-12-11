# See LICENSE file for full copyright and licensing details.

import unicodedata
from itertools import product

from odoo import _, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.float_utils import float_compare


class PracticeGradingRun(models.Model):
    _inherit = "practice.grading.run"

    def _scoped_search(self, company, model_name, domain, order=None):
        model = self.env[model_name].sudo().with_company(company).with_context(
            allowed_company_ids=[company.id]
        )
        domain = list(domain) + self._get_company_domain(model_name, company)
        return model.search(domain, order=order)

    def _normalize_product_label(self, value):
        decomposed = unicodedata.normalize("NFKD", value).casefold()
        return "".join(character for character in decomposed if character.isalnum())

    def _find_product_templates(self, company, name, aliases=None, extra_domain=None):
        domain = list(extra_domain or [])
        if not aliases:
            return self._scoped_search(
                company, "product.template", domain + [("name", "=", name)]
            )
        templates = self._scoped_search(company, "product.template", domain)
        normalized_name = self._normalize_product_label(name)
        exact_matches = templates.filtered(
            lambda template: self._normalize_product_label(template.name)
            == normalized_name
        )
        if exact_matches:
            return exact_matches
        normalized_aliases = {
            self._normalize_product_label(alias) for alias in aliases
        }
        exact_alias_matches = templates.filtered(
            lambda template: self._normalize_product_label(template.name)
            in normalized_aliases
        )
        if exact_alias_matches:
            return exact_alias_matches
        normalized_targets = normalized_aliases | {normalized_name}
        return templates.filtered(
            lambda template: any(
                self._normalize_product_label(template.name).startswith(target)
                for target in normalized_targets
            )
        )

    def _find_products(self, company, config):
        if config.get("product_code"):
            domain = [("default_code", "=", config["product_code"])]
        else:
            product_name = config["product_name"]
            aliases = config.get("product_aliases", {}).get(product_name)
            if aliases:
                templates = self._find_product_templates(
                    company, product_name, aliases
                )
                return self._scoped_search(
                    company,
                    "product.product",
                    [("product_tmpl_id", "in", templates.ids)],
                )
            domain = [("name", "=", product_name)]
        return self._scoped_search(company, "product.product", domain)

    def _product_move_line_domain(self, products):
        return [("product_id", "in", products.ids)]

    def _evidence(self, model_name, records, **details):
        return {
            "model": model_name,
            "record_ids": records.ids,
            "count": len(records),
            **details,
        }

    def _matches_quantity(self, actual, expected, product):
        return float_compare(
            actual,
            expected,
            precision_rounding=product.uom_id.rounding,
        ) == 0

    def _warehouse_roots(self, company):
        warehouses = self._scoped_search(company, "stock.warehouse", [])
        return warehouses.mapped("lot_stock_id")

    def _find_location(self, company, path):
        locations = self._warehouse_roots(company)
        for part in path.split("/"):
            locations = self._scoped_search(
                company,
                "stock.location",
                [
                    ("location_id", "in", locations.ids),
                    ("name", "=", part),
                    ("usage", "=", "internal"),
                ],
            )
            if not locations:
                return locations
        return locations

    def _location_path(self, location, root):
        parts = []
        while location and location != root:
            parts.append(location.name)
            location = location.location_id
        return "/".join(reversed(parts)) if location == root else False

    def _execute_verifier_workflow_linked(self, company, config):
        products = self._find_products(company, config)
        if not products:
            return "failed", self._evidence("product.product", products)
        lines = self._scoped_search(
            company,
            "purchase.order.line",
            [("product_id", "in", products.ids)],
        )
        matched_lines = self.env["purchase.order.line"]
        for line in lines:
            moves = line.move_ids
            if (
                config["workflow"] == "replenishment_purchase"
                or config.get("purchase_origin") == "replenishment"
            ) and not line.orderpoint_id:
                continue
            receipts = moves.mapped("picking_id").filtered(
                lambda picking: picking.state == "done"
                and picking.picking_type_id.code == "incoming"
            )
            states = config.get("required_purchase_state", ["purchase"])
            if (
                ("purchase" in states and line.order_id.state == "purchase")
                or ("done" in states and receipts)
                or config["workflow"] == "purchase_receipt_done" and receipts
            ):
                matched_lines |= line
        evidence = self._evidence(
            "purchase.order.line",
            matched_lines,
            workflow=config["workflow"],
            picking_ids=matched_lines.mapped("move_ids.picking_id").ids,
        )
        return ("passed" if matched_lines else "failed", evidence)

    def _execute_verifier_hierarchical_locations(self, company, config):
        def flatten_tree(tree, parent_path=()):
            paths = []
            for name, children in tree.items():
                path = parent_path + (name,)
                if children is True:
                    paths.append("/".join(path))
                else:
                    paths.extend(flatten_tree(children, path))
            return paths

        generic_tree = "expected_tree" in config
        if generic_tree:
            expected_paths = flatten_tree(config["expected_tree"])
        else:
            expected_paths = [
                "/".join(parts)
                for parts in product(
                    config["pasillos"],
                    config["estanterias"],
                    config["columnas"],
                    config["alturas"],
                )
            ]
        location_model = self.env["stock.location"]
        for root in self._warehouse_roots(company):
            descendants = self._scoped_search(
                company,
                "stock.location",
                [("id", "child_of", root.id), ("usage", "=", config["usage"])],
            )
            leaves = descendants.filtered(
                lambda location: not location.child_ids.filtered(
                    lambda child: child.usage == config["usage"]
                )
            )
            paths = {
                self._location_path(location, root): location
                for location in leaves
            }
            found_paths = [path for path in expected_paths if path in paths]
            matched = (
                len(found_paths) >= config["minimum_leaf_matches"]
                if generic_tree
                else len(found_paths) == config["expected_leaf_count"]
                and len(leaves) == config["expected_leaf_count"]
            )
            if matched:
                records = location_model.browse([paths[path].id for path in found_paths])
                details = {
                    "expected_leaf_count": (
                        len(expected_paths)
                        if generic_tree
                        else config["expected_leaf_count"]
                    ),
                    "found_leaf_count": len(leaves),
                    "paths": found_paths,
                }
                if generic_tree:
                    details["minimum_leaf_matches"] = config["minimum_leaf_matches"]
                evidence = self._evidence(
                    "stock.location",
                    records,
                    **details,
                )
                return "passed", evidence
        details = {"expected_paths": expected_paths}
        if generic_tree:
            details["minimum_leaf_matches"] = config["minimum_leaf_matches"]
        else:
            details["expected_leaf_count"] = config["expected_leaf_count"]
        return "failed", self._evidence("stock.location", location_model, **details)

    def _execute_verifier_putaway_rule(self, company, config):
        products = self._find_products(company, config)
        target = self._find_location(company, config["target_path"])
        rules = self._scoped_search(
            company,
            "stock.putaway.rule",
            [
                ("product_id", "in", products.ids),
                ("location_out_id", "in", target.ids),
                ("active", "=", True),
            ],
        )
        return ("passed" if rules else "failed", self._evidence(
            "stock.putaway.rule",
            rules,
            target_path=config["target_path"],
            product_ids=products.ids,
        ))

    def _execute_verifier_stock_move_destination(self, company, config):
        products = self._find_products(company, config)
        targets = self._find_location(company, config["destination_path"])
        lines = self._scoped_search(
            company,
            "stock.move.line",
            self._product_move_line_domain(products)
            + [
                ("state", "=", config["state"]),
                ("picking_id.picking_type_id.code", "=", config["picking_type"]),
                ("location_dest_id", "in", targets.ids),
            ],
        )
        quantity = sum(lines.mapped("quantity_product_uom"))
        passed = False
        for picking in lines.mapped("picking_id"):
            picking_quantity = sum(
                lines.filtered(lambda line: line.picking_id == picking).mapped(
                    "quantity_product_uom"
                )
            )
            if any(
                self._matches_quantity(picking_quantity, config["quantity"], product)
                for product in products
            ):
                passed = True
                break
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line",
            lines,
            quantity=quantity,
            expected_quantity=config["quantity"],
            destination_ids=targets.ids,
        ))

    def _execute_verifier_serial_receipt(self, company, config):
        products = self._find_products(company, config)
        targets = self._find_location(company, config["destination_path"])
        lines = self._scoped_search(
            company,
            "stock.move.line",
            self._product_move_line_domain(products)
            + [
                ("state", "=", config["state"]),
                ("picking_id.picking_type_id.code", "=", "incoming"),
                ("location_dest_id", "in", targets.ids),
                ("lot_id", "!=", False),
            ],
        )
        lots = lines.mapped("lot_id")
        count = len(set(lots.ids))
        passed = count >= config["minimum_serials"]
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line",
            lines,
            serial_count=count,
            minimum_serials=config["minimum_serials"],
            serial_names=lots.mapped("name"),
        ))

    def _execute_verifier_serial_delivery(self, company, config):
        products = self._find_products(company, config)
        lines = self._scoped_search(
            company,
            "stock.move.line",
            self._product_move_line_domain(products)
            + [
                ("state", "=", "done"),
                ("picking_id.picking_type_id.code", "=", "outgoing"),
                ("lot_id", "!=", False),
            ],
        )
        if config["require_related_sale"]:
            lines = lines.filtered(lambda line: line.move_id.sale_line_id)
        lots = lines.mapped("lot_id")
        quantity = sum(lines.mapped("quantity_product_uom"))
        matching_picking = self.env["stock.picking"]
        for picking in lines.mapped("picking_id"):
            picking_lines = lines.filtered(lambda line: line.picking_id == picking)
            picking_lots = picking_lines.mapped("lot_id")
            distinct_ok = (
                not config["require_distinct"]
                or len(set(picking_lots.ids)) == config["quantity"]
            )
            picking_quantity = sum(picking_lines.mapped("quantity_product_uom"))
            if distinct_ok and any(
                self._matches_quantity(picking_quantity, config["quantity"], product)
                for product in products
            ):
                matching_picking |= picking
        passed = bool(matching_picking)
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line",
            lines,
            quantity=quantity,
            serial_names=lots.mapped("name"),
            require_distinct=config["require_distinct"],
            matching_picking_ids=matching_picking.ids,
        ))

    def _execute_verifier_supplier_offer(self, company, config):
        products = self._find_products(company, config)
        sellers = self._scoped_search(
            company,
            "product.supplierinfo",
            [
                ("product_tmpl_id", "in", products.mapped("product_tmpl_id").ids),
                ("partner_id.ref", "=", config["vendor_ref"]),
                ("price", "=", config["price"]),
                ("min_qty", "=", config["min_qty"]),
                ("delay", "=", config["delay"]),
            ],
        )
        return ("passed" if sellers else "failed", self._evidence(
            "product.supplierinfo", sellers, product_ids=products.ids
        ))

    def _execute_verifier_linked_purchase_receipt(self, company, config):
        products = self._find_products(company, config)
        lines = self._scoped_search(
            company,
            "purchase.order.line",
            [
                ("product_id", "in", products.ids),
                ("partner_id.ref", "=", config["vendor_ref"]),
                ("product_qty", "=", config["qty"]),
                ("price_unit", "=", config["unit_price"]),
                ("order_id.state", "=", "purchase"),
            ],
        )
        receipts = lines.mapped("move_ids.picking_id").filtered(
            lambda picking: picking.state == config["receipt_state"]
            and picking.picking_type_id.code == "incoming"
        )
        matched = lines.filtered(
            lambda line: bool(line.move_ids.mapped("picking_id") & receipts)
        )
        return ("passed" if matched and receipts else "failed", self._evidence(
            "purchase.order.line",
            matched,
            receipt_ids=receipts.ids,
            product_ids=products.ids,
        ))

    def _execute_verifier_linked_return(self, company, config):
        products = self._find_products(company, config)
        sale_lines = self._scoped_search(
            company,
            "sale.order.line",
            [
                ("product_id", "in", products.ids),
                ("product_uom_qty", "=", config["original_sale_qty"]),
                ("order_id.state", "=", "sale"),
            ],
        )
        original_moves = self._scoped_search(
            company,
            "stock.move",
            [
                ("sale_line_id", "in", sale_lines.ids),
                ("state", "=", "done"),
                ("picking_id.picking_type_id.code", "=", "outgoing"),
            ],
        )
        returns = self._scoped_search(
            company,
            "stock.move",
            [
                ("origin_returned_move_id", "in", original_moves.ids),
                ("state", "=", config["state"]),
                ("location_dest_id.usage", "=", "internal"),
            ],
        )
        actual_quantity = sum(returns.mapped("product_qty"))
        passed = any(
            self._matches_quantity(actual_quantity, config["quantity"], product)
            for product in products
        )
        return ("passed" if passed else "failed", self._evidence(
            "stock.move",
            returns,
            original_move_ids=original_moves.ids,
            returned_quantity=actual_quantity,
        ))

    def _execute_verifier_return_same_serial(self, company, config):
        products = self._find_products(company, config)
        original_moves = self._sale_delivery_moves(company, products)
        returns = self._scoped_search(
            company,
            "stock.move",
            [
                ("origin_returned_move_id", "in", original_moves.ids),
                ("state", "=", "done"),
                ("location_dest_id.usage", "=", "internal"),
            ],
        )
        original_lines = original_moves.mapped("move_line_ids").filtered(
            lambda line: line.state == "done" and line.lot_id
        )
        return_lines = returns.mapped("move_line_ids").filtered(
            lambda line: line.state == "done" and line.lot_id
        )
        matching_lines = return_lines.filtered(
            lambda line: line.lot_id in original_lines.mapped("lot_id")
        )
        quantity = sum(matching_lines.mapped("quantity_product_uom"))
        passed = bool(matching_lines) and any(
            self._matches_quantity(quantity, config["returned_quantity"], product)
            for product in products
        )
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line",
            matching_lines,
            delivered_serials=original_lines.mapped("lot_id.name"),
            returned_serials=matching_lines.mapped("lot_id.name"),
            returned_quantity=quantity,
        ))

    def _execute_verifier_product_removal_configuration(self, company, config):
        products = self._find_products(company, config)
        matching = products.filtered(
            lambda product: product.tracking == config["tracking"]
            and (product.categ_id.removal_strategy_id.method or "").lower()
            == config["removal_strategy"]
            and (
                "expiration_enabled" not in config
                or product.product_tmpl_id.use_expiration_date
                == config["expiration_enabled"]
            )
        )
        return ("passed" if matching else "failed", self._evidence(
            "product.product",
            matching,
            expected_tracking=config["tracking"],
            expected_removal_strategy=config["removal_strategy"],
        ))

    def _lot_receipt_lines(self, company, product, lot_names):
        return self._scoped_search(
            company,
            "stock.move.line",
            [
                ("product_id", "=", product.id),
                ("lot_id.name", "in", lot_names),
                ("state", "=", "done"),
                ("picking_id.picking_type_id.code", "=", "incoming"),
            ],
            order="date, id",
        )

    def _execute_verifier_sequenced_lot_receipts(self, company, config):
        products = self._find_products(company, config)
        lot_names = [lot["name"] for lot in config["lots"]]
        all_lines = self.env["stock.move.line"]
        passed = bool(products)
        evidence_lots = {}
        for product in products:
            lines = self._lot_receipt_lines(company, product, lot_names)
            all_lines |= lines
            previous_date = False
            for expected_lot in config["lots"]:
                lot_lines = lines.filtered(lambda line: line.lot_id.name == expected_lot["name"])
                received = sum(lot_lines.mapped("quantity_product_uom"))
                first_date = min(lot_lines.mapped("date")) if lot_lines else False
                evidence_lots[expected_lot["name"]] = {
                    "received": received,
                    "expected": expected_lot["qty"],
                    "first_receipt": fields.Datetime.to_string(first_date) if first_date else False,
                }
                passed = passed and bool(lot_lines) and self._matches_quantity(
                    received, expected_lot["qty"], product
                )
                if previous_date and first_date:
                    passed = passed and previous_date < first_date
                previous_date = first_date or previous_date
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line", all_lines, lot_receipts=evidence_lots
        ))

    def _sale_delivery_moves(self, company, products):
        return self._scoped_search(
            company,
            "stock.move",
            [
                ("product_id", "in", products.ids),
                ("sale_line_id", "!=", False),
                ("state", "=", "done"),
                ("picking_id.picking_type_id.code", "=", "outgoing"),
            ],
        )

    def _execute_verifier_lot_delivery_split(self, company, config):
        products = self._find_products(company, config)
        lines = self._scoped_search(
            company,
            "stock.move.line",
            self._product_move_line_domain(products)
            + [
                ("state", "=", config["state"]),
                ("picking_id.picking_type_id.code", "=", "outgoing"),
            ],
        )
        if config["require_related_sale"]:
            lines = lines.filtered(lambda line: line.move_id.sale_line_id)
        expected = config["lot_quantities"]
        actual = {}
        total = sum(lines.mapped("quantity_product_uom"))
        passed = False
        for picking in lines.mapped("picking_id"):
            picking_lines = lines.filtered(lambda line: line.picking_id == picking)
            picking_actual = {}
            for line in picking_lines:
                lot_name = line.lot_id.name if line.lot_id else False
                picking_actual[lot_name] = (
                    picking_actual.get(lot_name, 0.0) + line.quantity_product_uom
                )
            quantities_match = set(picking_actual) == set(expected) and all(
                any(
                    self._matches_quantity(picking_actual[name], quantity, product)
                    for product in products
                )
                for name, quantity in expected.items()
            )
            picking_total = sum(picking_actual.values())
            if quantities_match and any(
                self._matches_quantity(picking_total, config["qty_total"], product)
                for product in products
            ):
                actual = picking_actual
                passed = True
                break
        if not actual:
            actual = {}
            for line in lines:
                lot_name = line.lot_id.name if line.lot_id else False
                actual[lot_name] = actual.get(lot_name, 0.0) + line.quantity_product_uom
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line",
            lines,
            actual_lot_quantities=actual,
            expected_lot_quantities=config["lot_quantities"],
            actual_total=total,
        ))

    def _execute_verifier_fefo_receipts_and_dates(self, company, config):
        products = self._find_products(company, config)
        lot_names = [lot["name"] for lot in config["lots"]]
        lots = self._scoped_search(
            company,
            "stock.lot",
            [("product_id", "in", products.ids), ("name", "in", lot_names)],
        )
        lines = self.env["stock.move.line"]
        passed = bool(products) and len(lots) == len(lot_names)
        details = {}
        for product in products:
            product_lines = self._lot_receipt_lines(company, product, lot_names)
            lines |= product_lines
            ordered_dates = []
            for expected_lot in config["lots"]:
                lot = lots.filtered(
                    lambda candidate: candidate.product_id == product
                    and candidate.name == expected_lot["name"]
                )
                lot_lines = product_lines.filtered(
                    lambda line: line.lot_id.name == expected_lot["name"]
                )
                received = sum(lot_lines.mapped("quantity_product_uom"))
                removal_date = lot.removal_date if lot else False
                first_arrival = min(lot_lines.mapped("date")) if lot_lines else False
                details[expected_lot["name"]] = {
                    "received": received,
                    "expected": expected_lot["qty"],
                    "removal_date": fields.Datetime.to_string(removal_date) if removal_date else False,
                    "first_arrival": fields.Datetime.to_string(first_arrival) if first_arrival else False,
                }
                passed = passed and bool(lot and removal_date and first_arrival)
                passed = passed and self._matches_quantity(
                    received, expected_lot["qty"], product
                )
                if config["removal_dates_must_be_future"]:
                    # Future at the time of the practice (the lot receipt), not
                    # at grading time: otherwise valid lots expire with time.
                    passed = passed and bool(
                        removal_date and first_arrival and removal_date > first_arrival
                    )
                ordered_dates.append((removal_date, first_arrival))
            if len(ordered_dates) == 2:
                first_removal, first_arrival = ordered_dates[0]
                second_removal, second_arrival = ordered_dates[1]
                passed = passed and second_removal < first_removal
                passed = passed and first_arrival < second_arrival
        return ("passed" if passed else "failed", self._evidence(
            "stock.move.line",
            lines,
            lot_dates=details,
            date_order=config["date_order"],
            arrival_order=config["arrival_order"],
        ))

    def _execute_verifier_service_project_practice(self, company, config):
        verifier = getattr(
            self, "_w42_%s_practice" % config["practice"], None
        )
        if not verifier:
            raise ValidationError(_("The service/project practice is not implemented."))
        if config["practice"] == "hourly":
            return verifier(
                company,
                config["check"],
                config["product_name"],
                config["project_name"],
                config.get("product_aliases", {}).get(config["product_name"]),
            )
        return verifier(company, config["check"], config.get("product_aliases", {}))

    def _execute_verifier_employee_timesheet_access(self, company, _config):
        employees = self._scoped_search(
            company,
            "hr.employee",
            [
                ("active", "=", True),
                ("user_id", "!=", False),
            ],
        )
        # The hourly cost is graded by its own criterion; here only the linked
        # user's ability to log real hours on projects/tasks is checked.
        timesheets = self._scoped_search(
            company,
            "account.analytic.line",
            [
                ("employee_id", "in", employees.ids),
                ("project_id", "!=", False),
                ("unit_amount", ">", 0),
            ],
        )
        used_employees = timesheets.mapped("employee_id")
        evidence = self._evidence(
            "hr.employee",
            used_employees,
            timesheet_ids=timesheets.ids,
        )
        return ("passed" if used_employees else "failed", evidence)

    def _w42_products(self, company, name, aliases=None):
        if aliases:
            return self._find_product_templates(
                company,
                name,
                aliases,
                [("type", "=", "service")],
            )
        # Small typos in the product name are accepted.
        return self._scoped_search(
            company, "product.template", [("type", "=", "service")]
        ).filtered(lambda template: self._names_match(template.name, name))

    def _w42_sale_lines(self, company, products):
        product_ids = (
            products.ids
            if products._name == "product.product"
            else products.mapped("product_variant_ids").ids
        )
        return self._scoped_search(
            company,
            "sale.order.line",
            [
                ("product_id", "in", product_ids),
                ("order_id.state", "=", "sale"),
                ("is_expense", "=", False),
            ],
        )

    def _w42_task_timesheets(self, company, task):
        return self._scoped_search(
            company,
            "account.analytic.line",
            [("task_id", "=", task.id), ("unit_amount", ">", 0)],
        )

    def _w42_task_is_ready(self, task, deadline=None, expected_user_ids=None):
        if task.state != "1_done" or not task.user_ids or not task.date_deadline:
            return False
        if expected_user_ids and not set(task.user_ids.ids).intersection(expected_user_ids):
            return False
        deadline_date = fields.Date.to_date(task.date_deadline)
        if deadline == "before_2026_10_27":
            return deadline_date < fields.Date.from_string("2026-10-27")
        if deadline == "2026_10_28":
            return deadline_date == fields.Date.from_string("2026-10-28")
        return True

    def _w42_task_in_practice_project(self, company, task, project, project_name):
        """Accept the task when it lives in the product's project or in a project
        of the student's own company with the expected name. Products linked by
        mistake to another company's homonymous project must not invalidate work
        actually done in the student's own project."""
        task_project = task.project_id
        if not task_project:
            return False
        if task_project == project:
            return True
        return (
            task_project.company_id == company
            and self._names_match(task_project.name, project_name)
        )

    def _w42_posted_invoice_lines(self, sale_line):
        return sale_line.invoice_lines.filtered(
            lambda invoice_line: invoice_line.move_id.state == "posted"
            and invoice_line.move_id.move_type == "out_invoice"
        )

    def _w42_amount_matches(self, actual, expected, currency):
        return float_compare(
            actual,
            expected,
            precision_rounding=currency.rounding,
        ) == 0

    def _w42_fixed_price_practice(self, company, check, product_aliases=None):
        product_name = "Revisiones seguridad móvil importe fijo"
        project_name = "Revisiones seguridad móvil"
        products = self._w42_products(
            company, product_name, (product_aliases or {}).get(product_name)
        )
        matched_lines = self.env["sale.order.line"]
        task_ids = []
        hours = 0.0
        invoiced = 0.0
        execution_passed = False
        invoice_passed = False
        for product in products:
            project = product.project_id
            if not (
                product.service_policy == "ordered_prepaid"
                and product.service_tracking == "task_global_project"
                and self._names_match(project.name, project_name)
                and product.list_price > 0
            ):
                continue
            for sale_line in self._w42_sale_lines(
                company, product.product_variant_ids
            ):
                task = sale_line.task_id
                if (
                    sale_line.product_uom_qty != 1
                    or not task
                    or not self._w42_task_in_practice_project(
                        company, task, project, project_name
                    )
                ):
                    continue
                timesheets = self._w42_task_timesheets(company, task)
                if timesheets and self._w42_task_is_ready(
                    task,
                    "before_2026_10_27",
                    timesheets.mapped("employee_id.user_id").ids,
                ):
                    execution_passed = True
                    task_ids.append(task.id)
                    hours += sum(timesheets.mapped("unit_amount"))
                    matched_lines |= sale_line
                invoice_lines = self._w42_posted_invoice_lines(sale_line)
                invoice_total = sum(invoice_lines.mapped("price_subtotal"))
                if (
                    not invoice_lines
                    or not self._w42_amount_matches(
                        invoice_total, sale_line.price_subtotal, sale_line.currency_id
                    )
                ):
                    continue
                invoice_passed = True
                matched_lines |= sale_line
                invoiced += invoice_total
        evidence = self._evidence(
            "sale.order.line",
            matched_lines,
            task_ids=task_ids,
            recorded_hours=hours,
            invoiced_untaxed=invoiced,
        )
        passed = execution_passed if check == "execution" else invoice_passed
        return ("passed" if passed else "failed", evidence)

    def _w42_hourly_practice(
        self, company, check, product_name, project_name, product_aliases=None
    ):
        products = self._w42_products(company, product_name, product_aliases)
        matched_lines = self.env["sale.order.line"]
        task_ids = []
        billed_hours = 0.0
        invoiced = 0.0
        execution_passed = False
        invoice_passed = False
        for product in products:
            project = product.project_id
            if not (
                product.service_policy == "delivered_timesheet"
                and product.service_type == "timesheet"
                and product.service_tracking == "task_global_project"
                and self._names_match(project.name, project_name)
                and product.list_price > 0
            ):
                continue
            for sale_line in self._w42_sale_lines(
                company, product.product_variant_ids
            ):
                task = sale_line.task_id
                if not task or not self._w42_task_in_practice_project(
                    company, task, project, project_name
                ):
                    continue
                description = (sale_line.name or "").strip()
                has_specific_description = bool(description) and (
                    description != product.name
                )
                timesheets = self._w42_task_timesheets(company, task)
                # The specific description belongs to the execution check only;
                # it must not invalidate a correct timesheet-based invoice.
                if has_specific_description and timesheets and self._w42_task_is_ready(
                    task,
                    "2026_10_28",
                    timesheets.mapped("employee_id.user_id").ids,
                ):
                    execution_passed = True
                    task_ids.append(task.id)
                    matched_lines |= sale_line
                invoice_lines = self._w42_posted_invoice_lines(sale_line)
                invoice_ids = invoice_lines.mapped("move_id")
                billed_timesheets = timesheets.filtered(
                    lambda line: line.so_line == sale_line
                    and line.timesheet_invoice_id in invoice_ids
                    and line.timesheet_invoice_type in {"billable_time", "timesheet_revenues"}
                )
                actual_hours = sum(billed_timesheets.mapped("unit_amount"))
                invoice_total = sum(invoice_lines.mapped("price_subtotal"))
                expected_total = actual_hours * sale_line.price_unit
                if actual_hours > 0 and invoice_lines and self._w42_amount_matches(
                        invoice_total, expected_total, sale_line.currency_id
                    ):
                    invoice_passed = True
                    billed_hours += actual_hours
                    invoiced += invoice_total
                    matched_lines |= sale_line
        evidence = self._evidence(
            "sale.order.line",
            matched_lines,
            task_ids=task_ids,
            billable_hours=billed_hours,
            invoiced_untaxed=invoiced,
        )
        passed = execution_passed if check == "execution" else invoice_passed
        return ("passed" if passed else "failed", evidence)

    def _w42_mixed_services_practice(self, company, check, product_aliases=None):
        product_aliases = product_aliases or {}
        fixed_name = "Auditoría inicial"
        hourly_name = "Sesión práctica para uso seguro del móvil"
        fixed_products = self._w42_products(
            company, fixed_name, product_aliases.get(fixed_name)
        ).filtered(
            lambda product: product.list_price == 50
            and product.service_policy == "ordered_prepaid"
            and product.service_tracking == "task_in_project"
        )
        hourly_products = self._w42_products(
            company, hourly_name, product_aliases.get(hourly_name)
        ).filtered(
            lambda product: product.list_price == 30
            and product.service_policy == "delivered_timesheet"
            and product.service_type == "timesheet"
            and product.service_tracking == "task_in_project"
        )
        fixed_lines = self._w42_sale_lines(
            company, fixed_products.mapped("product_variant_ids")
        )
        hourly_lines = self._w42_sale_lines(
            company, hourly_products.mapped("product_variant_ids")
        )
        matched_lines = self.env["sale.order.line"]
        project_ids = []
        billed_hours = 0.0
        invoiced = 0.0
        tasks_passed = False
        invoicing_passed = False
        for fixed_line in fixed_lines:
            for hourly_line in hourly_lines.filtered(
                lambda line: line.order_id == fixed_line.order_id
            ):
                fixed_task = fixed_line.task_id
                hourly_task = hourly_line.task_id
                project = fixed_task.project_id
                # The session is invoiced on timesheets, so its ordered quantity
                # is irrelevant: the delivered (logged) hours drive the invoice.
                if not (
                    fixed_line.product_uom_qty == 1
                    and fixed_task
                    and hourly_task
                    and project
                    and hourly_task.project_id == project
                    and project.sale_order_id == fixed_line.order_id
                ):
                    continue
                fixed_timesheets = self._w42_task_timesheets(company, fixed_task)
                hourly_timesheets = self._w42_task_timesheets(company, hourly_task)
                if (
                    fixed_timesheets
                    and hourly_timesheets
                    and self._w42_task_is_ready(
                        fixed_task,
                        expected_user_ids=fixed_timesheets.mapped("employee_id.user_id").ids,
                    )
                    and self._w42_task_is_ready(
                        hourly_task,
                        expected_user_ids=hourly_timesheets.mapped("employee_id.user_id").ids,
                    )
                ):
                    tasks_passed = True
                    matched_lines |= fixed_line | hourly_line
                hourly_invoice_lines = self._w42_posted_invoice_lines(hourly_line)
                hourly_invoice_ids = hourly_invoice_lines.mapped("move_id")
                billed_timesheets = hourly_timesheets.filtered(
                    lambda line: line.so_line == hourly_line
                    and line.timesheet_invoice_id in hourly_invoice_ids
                    and line.timesheet_invoice_type in {"billable_time", "timesheet_revenues"}
                )
                fixed_invoice_lines = self._w42_posted_invoice_lines(fixed_line)
                actual_hours = sum(billed_timesheets.mapped("unit_amount"))
                fixed_amount = sum(fixed_invoice_lines.mapped("price_subtotal"))
                hourly_amount = sum(hourly_invoice_lines.mapped("price_subtotal"))
                if (
                    actual_hours <= 0
                    or not fixed_invoice_lines
                    or not hourly_invoice_lines
                    or not self._w42_amount_matches(
                        fixed_amount, fixed_line.price_subtotal, fixed_line.currency_id
                    )
                    or not self._w42_amount_matches(
                        hourly_amount, actual_hours * hourly_line.price_unit,
                        hourly_line.currency_id,
                    )
                ):
                    continue
                invoicing_passed = True
                matched_lines |= fixed_line | hourly_line
                project_ids.append(project.id)
                billed_hours += actual_hours
                invoiced += fixed_amount + hourly_amount
        evidence = self._evidence(
            "sale.order.line",
            matched_lines,
            project_ids=project_ids,
            billed_session_hours=billed_hours,
            expected_untaxed_total=50 + 30 * billed_hours,
            invoiced_untaxed=invoiced,
        )
        passed = tasks_passed if check == "tasks" else invoicing_passed
        return ("passed" if passed else "failed", evidence)

    def _execute_verifier_repair_project_profitability(self, company, config):
        check = config["check"]
        required_tasks = ("Buscar materiales", "Cambiar pantalla")
        # Task names tolerate case, accents and small typos; duplicates are ok.
        candidate_tasks = self._scoped_search(
            company, "project.task", [("project_id", "!=", False)]
        ).filtered(
            lambda task: any(
                self._names_match(task.name, name) for name in required_tasks
            )
        )
        # The material purchase is graded at company level: it must not depend
        # on the state of the internal tasks. Its analytic imputation to the
        # repair project is graded by the profitability check.
        screen_purchase_lines = self._scoped_search(
            company,
            "purchase.order.line",
            [
                ("order_id.state", "in", ["purchase", "done"]),
                ("product_id.type", "!=", "service"),
                ("product_qty", ">", 0),
            ],
        )
        # Components of a manufacturing BOM (e.g. "Pantalla tm" in W44) are not
        # the repair screen even if their name contains "pantalla".
        bom_components = self._scoped_search(company, "mrp.bom.line", []).mapped(
            "product_id"
        ) if "mrp.bom.line" in self.env else self.env["product.product"]
        screen_purchase_lines = screen_purchase_lines.filtered(
            lambda line: "pantalla" in (line.product_id.name or "").casefold()
            and line.product_id not in bom_components
        )
        details = {}
        for project in candidate_tasks.mapped("project_id"):
            checks = {
                "invoice": False,
                "tasks": False,
                "purchase": bool(screen_purchase_lines),
            }
            tasks = candidate_tasks.filtered(lambda task: task.project_id == project)
            timesheets = self._scoped_search(
                company,
                "account.analytic.line",
                [
                    ("task_id", "in", tasks.ids),
                    ("unit_amount", ">", 0),
                ],
            )

            def task_is_done(task):
                task_lines = timesheets.filtered(lambda line: line.task_id == task)
                return bool(task_lines) and self._w42_task_is_ready(
                    task,
                    expected_user_ids=task_lines.mapped("employee_id.user_id").ids,
                )

            required_done = all(
                tasks.filtered(
                    lambda task, name=name: self._names_match(task.name, name)
                    and task_is_done(task)
                )
                for name in required_tasks
            )
            hours = sum(timesheets.mapped("unit_amount"))
            labor_cost = sum(abs(amount) for amount in timesheets.mapped("amount"))
            cost_is_correct = bool(timesheets) and all(
                timesheet.employee_id.hourly_cost == 25 for timesheet in timesheets
            ) and self._w42_amount_matches(
                labor_cost, hours * 25, company.currency_id
            )
            checks["tasks"] = required_done and cost_is_correct

            linked_sale_lines = project.sale_line_id | tasks.mapped("sale_line_id")
            if project.reinvoiced_sale_order_id:
                linked_sale_lines |= project.reinvoiced_sale_order_id.order_line.filtered(
                    lambda line: line.is_service and not line.is_expense
                )
            sale_lines = linked_sale_lines.filtered(
                lambda line: line.order_id.state == "sale"
                and line.is_service
                and self._w42_amount_matches(
                    line.price_subtotal, 300, line.currency_id
                )
            )
            valid_invoice_line = self.env["account.move.line"]
            for sale_line in sale_lines:
                invoice_lines = self._w42_posted_invoice_lines(sale_line)
                for invoice in invoice_lines.mapped("move_id"):
                    commercial_lines = invoice.invoice_line_ids.filtered(
                        lambda line: line.display_type == "product"
                    )
                    if (
                        len(commercial_lines) == 1
                        and commercial_lines[0] in invoice_lines
                        and self._w42_amount_matches(
                            invoice.amount_untaxed, 300, invoice.currency_id
                        )
                    ):
                        valid_invoice_line |= commercial_lines
            if valid_invoice_line:
                # Issued before the work: no timesheet may predate the invoice.
                first_work_date = (
                    min(timesheets.mapped("create_date")) if timesheets else None
                )
                checks["invoice"] = not first_work_date or all(
                    invoice_line.move_id.create_date <= first_work_date
                    for invoice_line in valid_invoice_line
                )

            project_purchase_lines = (
                screen_purchase_lines.filtered(
                    lambda line: self._w42_distribution_has_account(
                        line.analytic_distribution, project.account_id
                    )
                )
                if project.account_id
                else self.env["purchase.order.line"]
            )
            material_cost = sum(project_purchase_lines.mapped("price_subtotal"))
            revenue = sum(valid_invoice_line.mapped("price_subtotal"))
            profit = revenue - labor_cost - material_cost
            checks["profitability"] = (
                checks["tasks"] and checks["invoice"] and bool(project_purchase_lines)
            )
            evidence = self._evidence(
                "project.project",
                project,
                task_ids=tasks.ids,
                timesheet_ids=timesheets.ids,
                purchase_line_ids=screen_purchase_lines.ids,
                project_purchase_line_ids=project_purchase_lines.ids,
                customer_invoice_line_ids=valid_invoice_line.ids,
                hours=hours,
                labor_cost=company.currency_id.round(labor_cost),
                material_cost=company.currency_id.round(material_cost),
                revenue=company.currency_id.round(revenue),
                profitability=company.currency_id.round(profit),
                checks=checks,
            )
            details[project.id] = evidence
            if checks.get(check, False):
                return "passed", evidence
        if check == "purchase" and screen_purchase_lines:
            return "passed", self._evidence(
                "purchase.order.line", screen_purchase_lines
            )
        return "failed", {
            "check": check,
            "projects_checked": list(details),
            "purchase_line_ids": screen_purchase_lines.ids,
            "evidence": details,
        }

    def _w42_distribution_has_account(self, distribution, account):
        return bool(
            distribution
            and any(
                str(account.id) in account_ids.split(",")
                and abs(percentage - 100) < 0.000001
                for account_ids, percentage in distribution.items()
            )
        )

    def _sales_practice_products(self, company, config):
        names = ("Televisión", "Portátil MSI", "Ratón", "Teclado")
        aliases = config.get("product_aliases", {})
        return {
            name: self._find_product_templates(
                company, name, aliases.get(name)
            )
            for name in names
        }

    def _sales_practice_customers(self, company):
        """Customers are partners ranked as customers or with a sales order in
        the company: the rank only increases when an invoice is posted, so
        customers with confirmed but uninvoiced orders must count as well."""
        ranked = self._scoped_search(
            company, "res.partner", [("customer_rank", ">", 0)]
        )
        ordered = self._scoped_search(
            company, "sale.order", [("company_id", "=", company.id)]
        ).mapped("partner_id.commercial_partner_id")
        return ranked | ordered

    def _sales_practice_default_pricelist(self, company):
        all_customers = self._sales_practice_customers(company)
        company_orders = self._scoped_search(
            company,
            "sale.order",
            [
                ("company_id", "=", company.id),
                ("partner_id", "in", all_customers.ids),
            ],
        )
        customers_with_company_sales = set(
            company_orders.mapped("partner_id.commercial_partner_id").ids
        )
        all_customers = all_customers.filtered(
            lambda customer: customer.company_id == company
            or customer.commercial_partner_id.id in customers_with_company_sales
        )
        # Customers created for the later exercises (with the discount or the
        # volume pricelist) are not the pre-existing customers.
        discount_lists = self._sales_practice_pricelist_by_name(
            company, "Tarifa descuentos"
        ) | self._sales_practice_pricelist_by_name(company, "Tarifa volumen W40 III")
        new_discount_customers = self.env["res.partner"]
        for discount_list in discount_lists:
            new_discount_customers |= all_customers.filtered(
                lambda customer: customer.with_company(
                    company
                ).property_product_pricelist
                == discount_list
                and customer.create_date >= discount_list.create_date
            )
        customers = all_customers - new_discount_customers
        pricelists = self.env["product.pricelist"]
        missing_pricelist = False
        for customer in customers:
            pricelist = customer.with_company(company).property_product_pricelist
            pricelists |= pricelist
            missing_pricelist = missing_pricelist or not pricelist
        if not customers or missing_pricelist or len(pricelists) != 1:
            return customers, self.env["product.pricelist"]
        return customers, pricelists

    def _sales_practice_prices_match(self, actual, expected, currency):
        return float_compare(
            actual, expected, precision_rounding=currency.rounding
        ) == 0

    def _sales_practice_confirmed_order(
        self,
        company,
        pricelist,
        expected_lines,
        expected_total,
        expected_products,
        customers=None,
        require_partner_pricelist=True,
    ):
        orders = self._scoped_search(
            company, "sale.order", [("state", "=", "sale")]
        )
        expected_names = set(expected_lines)
        customer_ids = (
            set(customers.mapped("commercial_partner_id").ids) if customers else None
        )
        matched = self.env["sale.order"]
        for order in orders:
            if order.pricelist_id != pricelist:
                continue
            if require_partner_pricelist and (
                order.partner_id.commercial_partner_id.with_company(
                    company
                ).property_product_pricelist
                != pricelist
            ):
                continue
            if (
                customer_ids
                and order.partner_id.commercial_partner_id.id not in customer_ids
            ):
                continue
            lines = order.order_line.filtered(lambda line: not line.display_type)
            if len(lines) != len(expected_lines):
                continue
            found = {}
            for line in lines:
                matched_names = [
                    name
                    for name in expected_names
                    if line.product_id.product_tmpl_id in expected_products[name]
                ]
                if len(matched_names) != 1 or matched_names[0] in found:
                    break
                name = matched_names[0]
                quantity, unit_price = expected_lines[name]
                if not self._matches_quantity(
                    line.product_uom_qty, quantity, line.product_id
                ) or not self._sales_practice_prices_match(
                    line.price_subtotal / line.product_uom_qty,
                    unit_price,
                    order.currency_id,
                ):
                    break
                found[name] = line
            if (
                set(found) == expected_names
                and self._sales_practice_prices_match(
                    order.amount_untaxed, expected_total, order.currency_id
                )
            ):
                matched |= order
        return matched

    def _sales_practice_pricelist_by_name(self, company, name):
        return self._scoped_search(
            company, "product.pricelist", [("name", "=", name)]
        )

    def _sales_practice_baseline_rules(self, company, pricelist, products):
        expected_prices = {
            "Televisión": 950,
            "Portátil MSI": 1300,
            "Ratón": 30,
            "Teclado": 40,
        }
        items = self._scoped_search(
            company,
            "product.pricelist.item",
            [("pricelist_id", "=", pricelist.id)],
        )
        matched_items = self.env["product.pricelist.item"]
        for name, price in expected_prices.items():
            template = products[name]
            matching = items.filtered(
                lambda item: item.applied_on == "1_product"
                and item.product_tmpl_id == template
                and item.compute_price == "fixed"
                and item.min_quantity <= 1
                and self._sales_practice_prices_match(
                    item.fixed_price, price, company.currency_id
                )
            )
            if not matching:
                return self.env["product.pricelist.item"]
            matched_items |= matching[:1]
        return matched_items

    def _sales_practice_discount_rules(self, company, pricelist, baseline, products):
        categories = products["Ratón"].categ_id
        if (
            not categories
            or categories.name != "Accesorios"
            or products["Teclado"].categ_id != categories
        ):
            return self.env["product.pricelist.item"]
        items = self._scoped_search(
            company,
            "product.pricelist.item",
            [("pricelist_id", "=", pricelist.id)],
        )

        def matches(item, selector, target, percent):
            # A formula rule with only a discount over the base pricelist is
            # equivalent to a percentage rule over that pricelist.
            if item.compute_price == "percentage":
                discount_matches = item.percent_price == percent
            elif item.compute_price == "formula":
                discount_matches = (
                    item.price_discount == percent
                    and not item.price_surcharge
                    and not item.price_round
                    and not item.price_min_margin
                    and not item.price_max_margin
                )
            else:
                discount_matches = False
            return (
                discount_matches
                and item.base == "pricelist"
                and item.base_pricelist_id == baseline
                and item.min_quantity == 0
                and getattr(item, selector) == target
            )

        television_rule = items.filtered(
            lambda item: item.applied_on == "1_product"
            and matches(item, "product_tmpl_id", products["Televisión"], 20)
        )
        accessory_rule = items.filtered(
            lambda item: item.applied_on == "2_product_category"
            and matches(item, "categ_id", categories, 10)
        )
        broad_rules = items.filtered(lambda item: item.applied_on == "3_global")
        laptop_rules = items.filtered(
            lambda item: item.applied_on in {"1_product", "0_product_variant"}
            and (
                item.product_tmpl_id == products["Portátil MSI"]
                or item.product_id.product_tmpl_id == products["Portátil MSI"]
            )
        )
        if television_rule and accessory_rule and not broad_rules and not laptop_rules:
            return television_rule[:1] | accessory_rule[:1]
        return self.env["product.pricelist.item"]

    def _execute_verifier_sales_pricelist_practice(self, company, config):
        check = config["check"]
        products = self._sales_practice_products(company, config)
        missing_products = any(len(records) != 1 for records in products.values())
        evidence = {
            "check": check,
            "product_ids": {name: records.ids for name, records in products.items()},
        }

        if check == "products":
            categories = (
                products["Ratón"].categ_id
                if len(products["Ratón"]) == 1
                else self.env["product.category"]
            )
            valid = (
                not missing_products
                and categories.name == "Accesorios"
                and all(products[name].sale_ok for name in products)
                and all(
                    products[name].list_price > 0
                    for name in ("Ratón", "Teclado")
                )
                and all(
                    products[name].categ_id == categories
                    for name in ("Ratón", "Teclado")
                )
            )
            evidence.update(
                category_ids=categories.ids,
                reference_prices={
                    name: products[name].list_price
                    for name in ("Ratón", "Teclado")
                    if len(products[name]) == 1
                },
            )
            return ("passed" if valid else "failed", evidence)

        customers, baseline_lists = self._sales_practice_default_pricelist(company)
        baseline = baseline_lists[:1]
        evidence.update(
            existing_customer_ids=customers.ids,
            baseline_pricelist_ids=baseline_lists.ids,
        )
        if check == "default_prices":
            rules = (
                self._sales_practice_baseline_rules(company, baseline, products)
                if baseline and not missing_products
                else self.env["product.pricelist.item"]
            )
            valid = bool(customers and baseline and rules and len(rules) == 4)
            evidence.update(rule_ids=rules.ids)
            return ("passed" if valid else "failed", evidence)

        if check == "default_order":
            order = (
                self._sales_practice_confirmed_order(
                    company,
                    baseline,
                    {
                        "Televisión": (2, 950),
                        "Portátil MSI": (1, 1300),
                        "Ratón": (3, 30),
                        "Teclado": (2, 40),
                    },
                    3370,
                    products,
                    customers,
                )
                if baseline
                else self.env["sale.order"]
            )
            evidence.update(order_ids=order.ids, expected_untaxed_total=3370)
            return ("passed" if order else "failed", evidence)

        if check in {
            "discount_rules",
            "discount_customer",
            "discount_order",
            "priority_order",
        }:
            discount_lists = self._sales_practice_pricelist_by_name(
                company, "Tarifa descuentos"
            )
            discount_list = discount_lists[:1]
            evidence["discount_pricelist_ids"] = discount_lists.ids
            if check == "discount_rules":
                rules = (
                    self._sales_practice_discount_rules(
                        company, discount_list, baseline, products
                    )
                    if discount_list and baseline and not missing_products
                    else self.env["product.pricelist.item"]
                )
                evidence["rule_ids"] = rules.ids
                return (
                    "passed"
                    if len(discount_lists) == 1 and len(rules) == 2
                    else "failed",
                    evidence,
                )
            possible_discount_customers = (
                self._sales_practice_customers(company)
                if discount_list
                else self.env["res.partner"]
            )
            discounted_customers = possible_discount_customers.filtered(
                lambda customer: customer.with_company(
                    company
                ).property_product_pricelist
                == discount_list
                and customer.create_date >= discount_list.create_date
            )
            evidence["discount_customer_ids"] = discounted_customers.ids
            if check == "discount_customer":
                linked_customers = discounted_customers.filtered(
                    lambda customer: customer.with_company(
                        company
                    ).property_product_pricelist
                    == discount_list
                )
                evidence["linked_customer_ids"] = linked_customers.ids
                return (
                    "passed" if discount_list and linked_customers else "failed",
                    evidence,
                )
            if check == "discount_order":
                lines = {
                    "Televisión": (2, 760),
                    "Portátil MSI": (1, 1300),
                    "Ratón": (3, 27),
                    "Teclado": (2, 36),
                }
                total = 2973
            else:
                lines = {
                    "Televisión": (1, 760),
                    "Portátil MSI": (2, 1300),
                    "Ratón": (5, 27),
                    "Teclado": (5, 36),
                }
                total = 3675
            order = (
                self._sales_practice_confirmed_order(
                    company,
                    discount_list,
                    lines,
                    total,
                    products,
                    discounted_customers,
                )
                if discount_list and discounted_customers
                else self.env["sale.order"]
            )
            evidence.update(order_ids=order.ids, expected_untaxed_total=total)
            return ("passed" if order else "failed", evidence)

        if check in {"volume_rule", "volume_order"}:
            volume_lists = self._sales_practice_pricelist_by_name(
                company, "Tarifa volumen W40 III"
            )
            volume_list = volume_lists[:1]
            evidence["volume_pricelist_ids"] = volume_lists.ids
            if check == "volume_rule":
                items = self._scoped_search(
                    company,
                    "product.pricelist.item",
                    [("pricelist_id", "=", volume_list.id)]
                    if volume_list
                    else [("id", "=", 0)],
                )
                mouse = products["Ratón"]
                rules = items.filtered(
                    lambda item: item.applied_on == "1_product"
                    and item.product_tmpl_id == mouse
                    and item.compute_price == "fixed"
                    and item.min_quantity == 10
                    and self._sales_practice_prices_match(
                        item.fixed_price, 24, company.currency_id
                    )
                )
                base_rules = items.filtered(
                    lambda item: item.applied_on == "3_global"
                    and item.compute_price == "formula"
                    and item.base == "pricelist"
                    and item.base_pricelist_id == baseline
                    and item.min_quantity == 0
                    and item.price_discount == 0
                )
                other_mouse_rules = items.filtered(
                    lambda item: (
                        item.applied_on == "1_product"
                        and item.product_tmpl_id == mouse
                        or item.applied_on == "0_product_variant"
                        and item.product_id.product_tmpl_id == mouse
                    )
                    and item not in rules
                    and item.min_quantity < 10
                )
                evidence["rule_ids"] = rules.ids
                evidence["base_rule_ids"] = base_rules.ids
                # A global rule deriving from the base pricelist is reported as
                # evidence but not required: the statement only asks for the
                # quantity-based mouse rule.
                return (
                    "passed"
                    if len(volume_lists) == 1 and rules and not other_mouse_rules
                    else "failed",
                    evidence,
                )
            order = (
                self._sales_practice_confirmed_order(
                    company,
                    volume_list,
                    {"Ratón": (10, 24)},
                    240,
                    products,
                    require_partner_pricelist=False,
                )
                if volume_list and not missing_products
                else self.env["sale.order"]
            )
            evidence.update(order_ids=order.ids, expected_untaxed_total=240)
            return ("passed" if order else "failed", evidence)

        raise ValidationError(_("The sales/pricelist check is not supported."))

    # ------------------------------------------------------------------
    # Manufacturing practice (W44)
    # ------------------------------------------------------------------

    def _mrp_name_matches(self, actual, expected):
        """Tolerant name match plus a short suffix (e.g. "Tornillos tm",
        "Cera natural (g)") for names long enough to be unambiguous."""
        if self._names_match(actual, expected):
            return True
        actual_key = self._normalize_name(actual)
        expected_key = self._normalize_name(expected)
        return (
            len(expected_key) >= 8
            and actual_key.startswith(expected_key)
            and len(actual_key) - len(expected_key) <= 3
        )

    def _mrp_templates(self, company, name):
        return self._scoped_search(company, "product.template", []).filtered(
            lambda template: self._mrp_name_matches(template.name, name)
        )

    def _mrp_uom_root(self, uom):
        while uom.relative_uom_id:
            uom = uom.relative_uom_id
        return uom

    def _mrp_quantity_in(self, quantity, from_uom, to_uom):
        """Convert only between units sharing the same reference unit."""
        if not from_uom or not to_uom:
            return None
        if self._mrp_uom_root(from_uom) != self._mrp_uom_root(to_uom):
            return None
        return from_uom._compute_quantity(quantity, to_uom, round=False)

    def _mrp_has_manufacture_route(self, template, company):
        """Product or category route, or the effective route of its reorder
        rule (Odoo resolves Manufacture there when the product has a BOM)."""
        orderpoints = self._scoped_search(
            company,
            "stock.warehouse.orderpoint",
            [("product_id.product_tmpl_id", "=", template.id)],
        )
        routes = (
            template.route_ids
            | template.categ_id.total_route_ids
            | orderpoints.mapped("effective_route_id")
        )
        return any(rule.action == "manufacture" for rule in routes.rule_ids)

    def _mrp_bom(self, company, product_name):
        templates = self._mrp_templates(company, product_name)
        return self._scoped_search(
            company,
            "mrp.bom",
            [("product_tmpl_id", "in", templates.ids), ("type", "=", "normal")],
        )

    def _mrp_bom_component_issues(self, bom, components):
        issues = []
        for component in components:
            lines = bom.bom_line_ids.filtered(
                lambda line: self._mrp_name_matches(
                    line.product_id.name, component["name"]
                )
            )
            if not lines:
                issues.append("%s: missing" % component["name"])
                continue
            expected_uom = self.env.ref(
                component.get("uom", "uom.product_uom_unit"), raise_if_not_found=False
            )
            per_unit = []
            for line in lines:
                quantity = self._mrp_quantity_in(
                    line.product_qty / (bom.product_qty or 1.0),
                    line.product_uom_id,
                    expected_uom,
                )
                per_unit.append(quantity)
            total = sum(quantity for quantity in per_unit if quantity is not None)
            if None in per_unit:
                issues.append(
                    "%s: unit %s not convertible"
                    % (component["name"], lines.mapped("product_uom_id.name"))
                )
            elif abs(total - component["qty"]) > 1e-6:
                issues.append("%s: %s instead of %s" % (component["name"], total, component["qty"]))
        return issues

    def _mrp_is_replenishment_purchase(self, line):
        origin = (line.order_id.origin or "").casefold()
        return bool(line.orderpoint_id) or "op/" in origin or any(
            marker in origin for marker in ("informe de reposici", "replenishment report")
        )

    def _mrp_is_orderpoint_production(self, production):
        return bool(production.orderpoint_id) or (production.origin or "").startswith("OP/")

    def _mrp_productions(self, company, product_name, config):
        templates = self._mrp_templates(company, product_name)
        productions = self._scoped_search(
            company,
            "mrp.production",
            [("product_id.product_tmpl_id", "in", templates.ids), ("state", "=", "done")],
        )
        source = config.get("source", "any")
        if source == "orderpoint":
            productions = productions.filtered(self._mrp_is_orderpoint_production)
        elif source == "manual":
            productions = productions.filtered(
                lambda production: not self._mrp_is_orderpoint_production(production)
            )
        if config.get("quantity"):
            productions = productions.filtered(
                lambda production: abs(production.qty_produced - config["quantity"]) < 1e-6
            )
        return productions

    def _mrp_consumes_bom(self, production):
        bom = production.bom_id
        if not bom or not production.qty_produced:
            return False
        ratio = production.qty_produced / (bom.product_qty or 1.0)
        raw_moves = production.move_raw_ids.filtered(lambda move: move.state == "done")
        for line in bom.bom_line_ids:
            expected = line.product_uom_id._compute_quantity(
                line.product_qty * ratio, line.product_id.uom_id, round=False
            )
            consumed = sum(
                raw_moves.filtered(lambda move: move.product_id == line.product_id).mapped(
                    "product_qty"
                )
            )
            if abs(consumed - expected) > max(1e-6, line.product_id.uom_id.rounding):
                return False
        return True

    def _mrp_production_is_traced(self, production, serial_components=()):
        finished_lots = production.move_finished_ids.filtered(
            lambda move: move.product_id == production.product_id and move.state == "done"
        ).move_line_ids.lot_id
        if len(finished_lots) < production.qty_produced:
            return False
        done_raw_moves = production.move_raw_ids.filtered(lambda move: move.state == "done")
        for move in done_raw_moves:
            if move.product_id.tracking != "none" and any(
                not line.lot_id for line in move.move_line_ids if line.quantity
            ):
                return False
        # The components that must be serialized have to be actually consumed
        # (not cancelled) and every consumed unit must carry its serial number.
        for name in serial_components:
            moves = done_raw_moves.filtered(
                lambda move: self._mrp_name_matches(move.product_id.name, name)
            )
            lines = moves.move_line_ids.filtered("quantity")
            if not lines or any(not line.lot_id for line in lines):
                return False
        return True

    def _mrp_sales(self, company, product_name, quantity):
        templates = self._mrp_templates(company, product_name)
        sale_lines = self._scoped_search(
            company,
            "sale.order.line",
            [
                ("product_id.product_tmpl_id", "in", templates.ids),
                ("order_id.state", "=", "sale"),
            ],
        )
        orders = sale_lines.mapped("order_id")
        return orders.filtered(
            lambda order: abs(
                sum(
                    order.order_line.filtered(
                        lambda line: line.product_id.product_tmpl_id in templates
                    ).mapped("product_uom_qty")
                )
                - quantity
            )
            < 1e-6
        ), templates

    def _execute_verifier_manufacturing_practice(self, company, config):
        check = config["check"]
        product_name = config.get("product")
        components = config.get("components", [])
        evidence = {"check": check}
        passed = False

        if check == "product_setup":
            templates = self._mrp_templates(company, product_name).filtered(
                lambda template: template.is_storable
                and self._mrp_has_manufacture_route(template, company)
                and (
                    not config.get("tracking")
                    or template.tracking == config["tracking"]
                )
            )
            issues = []
            for component in components:
                matches = self._mrp_templates(company, component["name"]).filtered(
                    lambda template: template.type == "consu"
                    and (
                        not component.get("tracking")
                        or template.tracking == component["tracking"]
                    )
                )
                if not matches:
                    issues.append(component["name"])
            evidence.update(product_ids=templates.ids, component_issues=issues)
            passed = bool(templates) and not issues

        elif check == "bom":
            details = {}
            for bom in self._mrp_bom(company, product_name):
                details[bom.id] = self._mrp_bom_component_issues(bom, components)
                if not details[bom.id]:
                    passed = True
            evidence["bom_issues"] = details

        elif check in {"replenishment", "suppliers", "orderpoints"}:
            issues = []
            for component in components:
                templates = self._mrp_templates(company, component["name"])
                ok = False
                for template in templates:
                    sellers = template.seller_ids
                    if check == "suppliers":
                        country = config.get("vendor_country")
                        hint = self._normalize_name(config.get("vendor_name_hint", ""))
                        sellers = sellers.filtered(
                            lambda seller: (
                                country and seller.partner_id.country_id.code == country
                            )
                            or (hint and hint in self._normalize_name(seller.partner_id.name))
                        )
                    orderpoints = self._scoped_search(
                        company,
                        "stock.warehouse.orderpoint",
                        [("product_id.product_tmpl_id", "=", template.id)],
                    )
                    if check == "orderpoints":
                        orderpoints = orderpoints.filtered(
                            lambda orderpoint: abs(orderpoint.product_min_qty - component["min"]) < 1e-6
                            and abs(orderpoint.product_max_qty - component["max"]) < 1e-6
                        )
                        ok = ok or bool(orderpoints)
                    elif check == "suppliers":
                        ok = ok or bool(sellers)
                    else:
                        # The replenishment report creates temporary manual
                        # rules and removes them once ordered: a purchase it
                        # generated proves the rule existed.
                        report_purchases = self._scoped_search(
                            company,
                            "purchase.order.line",
                            [("product_id.product_tmpl_id", "=", template.id)],
                        ).filtered(self._mrp_is_replenishment_purchase)
                        ok = ok or bool(sellers and (orderpoints or report_purchases))
                if not ok:
                    issues.append(component["name"])
            evidence["component_issues"] = issues
            passed = not issues

        elif check == "purchases":
            issues = []
            lines_found = self.env["purchase.order.line"]
            for component in components:
                templates = self._mrp_templates(company, component["name"])
                lines = self._scoped_search(
                    company,
                    "purchase.order.line",
                    [
                        ("product_id.product_tmpl_id", "in", templates.ids),
                        ("order_id.state", "in", ["purchase", "done"]),
                        ("qty_received", ">", 0),
                    ],
                )
                if config.get("purchase_origin") == "replenishment":
                    lines = lines.filtered(self._mrp_is_replenishment_purchase)
                if not lines:
                    issues.append(component["name"])
                lines_found |= lines
            evidence.update(purchase_line_ids=lines_found.ids, component_issues=issues)
            passed = not issues

        elif check == "production":
            productions = self._mrp_productions(company, product_name, config)
            valid = self.env["mrp.production"]
            for production in productions:
                if config.get("consume_bom") and not self._mrp_consumes_bom(production):
                    continue
                operations = config.get("workorders") or []
                if operations:
                    workorders = production.workorder_ids
                    if not workorders or any(workorder.state != "done" for workorder in workorders):
                        continue
                    if not all(
                        any(self._names_match(workorder.name, name) for workorder in workorders)
                        for name in operations
                    ):
                        continue
                valid |= production
            evidence.update(production_ids=valid.ids, candidate_ids=productions.ids)
            passed = bool(valid)

        elif check == "traceability":
            productions = self._mrp_productions(company, product_name, {})
            serial_components = [
                component["name"]
                for component in components
                if component.get("tracking") == "serial"
            ]
            untraced = productions.filtered(
                lambda production: not self._mrp_production_is_traced(
                    production, serial_components
                )
            )
            evidence.update(production_ids=productions.ids, untraced_production_ids=untraced.ids)
            passed = bool(productions) and not untraced

        elif check in {"delivery_split", "single_invoice"}:
            orders, templates = self._mrp_sales(company, product_name, config["quantity"])
            details = {}
            for order in orders:
                pickings = order.picking_ids.filtered(
                    lambda picking: picking.picking_type_code == "outgoing"
                    and picking.state == "done"
                    and picking.move_ids.filtered(
                        lambda move: move.product_id.product_tmpl_id in templates
                    )
                )
                delivered = [
                    sum(
                        picking.move_ids.filtered(
                            lambda move: move.product_id.product_tmpl_id in templates
                        ).mapped("quantity")
                    )
                    for picking in pickings.sorted("date_done")
                ]
                invoices = order.invoice_ids.filtered(
                    lambda move: move.move_type == "out_invoice" and move.state == "posted"
                )
                details[order.id] = {"deliveries": delivered, "invoice_ids": invoices.ids}
                if check == "delivery_split":
                    if (
                        len(delivered) >= 2
                        and abs(sum(delivered) - config["quantity"]) < 1e-6
                        and 0 < delivered[0] < config["quantity"]
                        and pickings.filtered("backorder_id")
                    ):
                        passed = True
                else:
                    invoiced = sum(
                        invoices.invoice_line_ids.filtered(
                            lambda line: line.product_id.product_tmpl_id in templates
                        ).mapped("quantity")
                    )
                    last_delivery = max(pickings.mapped("date_done")) if pickings else None
                    if (
                        len(invoices) == 1
                        and abs(invoiced - config["quantity"]) < 1e-6
                        and abs(sum(delivered) - config["quantity"]) < 1e-6
                        and last_delivery
                        and invoices.create_date >= last_delivery
                    ):
                        passed = True
            evidence["sale_orders"] = details

        elif check == "workcenter_operations":
            operations = config.get("operations", [])
            workcenters = self._scoped_search(company, "mrp.workcenter", [])
            details = {}
            for bom in self._mrp_bom(company, product_name):
                matched = [
                    bom.operation_ids.filtered(
                        lambda operation, name=name: self._names_match(operation.name, name)
                    )
                    for name in operations
                ]
                used_workcenters = self.env["mrp.workcenter"].union(
                    *[operation.workcenter_id for operation in matched]
                )
                details[bom.id] = [
                    (operation.name, operation.workcenter_id.name)
                    for operation in bom.operation_ids
                ]
                if all(matched) and len(used_workcenters) >= len(operations):
                    passed = True
            evidence.update(workcenter_ids=workcenters.ids, bom_operations=details)
            passed = passed and len(workcenters) >= len(operations)

        else:
            raise ValidationError(_("The manufacturing check is not supported."))
        return ("passed" if passed else "failed", evidence)

    # ------------------------------------------------------------------
    # W45: accounting practice (payment modes, mandates, remittances,
    # grouped vendor bills, payroll entries and the AEAT 303 model).
    # ------------------------------------------------------------------
    def _acc_since_domain(self, config):
        since = config.get("since")
        if not since:
            return []
        return [("create_date", ">=", fields.Datetime.to_datetime(since))]

    def _acc_modes(self, company, method=None, payment_type=None, name=None):
        domain = []
        if method:
            domain.append(("payment_method_id.code", "=", method))
        if payment_type:
            domain.append(("payment_method_id.payment_type", "=", payment_type))
        modes = self._scoped_search(company, "account.payment.mode", domain)
        if name:
            modes = modes.filtered(lambda mode: self._names_match(mode.name, name))
        return modes

    def _acc_valid_mandates(self, company, config=None):
        return self._scoped_search(
            company,
            "account.banking.mandate",
            [("state", "=", "valid"), ("partner_id", "!=", company.partner_id.id)]
            + self._acc_since_domain(config or {}),
        )

    def _acc_partner_payment_mode(self, company, partner, field_name):
        return partner.sudo().with_company(company)[field_name]

    def _acc_account_code(self, company, account):
        return account.sudo().with_company(company).code or ""

    def _acc_vendors(self, company):
        orders = self._scoped_search(
            company, "purchase.order", [("state", "in", ["purchase", "done"])]
        )
        return orders.mapped("partner_id.commercial_partner_id")

    def _acc_sct_vendors(self, company):
        sct_modes = self._acc_modes(company, method="sepa_credit_transfer")
        return self._acc_vendors(company).filtered(
            lambda partner: self._acc_partner_payment_mode(
                company, partner, "supplier_payment_mode_id"
            )
            in sct_modes
        )

    def _acc_payment_orders(self, company, payment_type, method, config):
        orders = self._scoped_search(
            company,
            "account.payment.order",
            [("payment_type", "=", payment_type), ("state", "!=", "cancel")]
            + self._acc_since_domain(config),
        )
        return orders.filtered(
            lambda order: order.payment_line_ids
            and order.payment_mode_id.payment_method_id.code == method
        )

    def _acc_order_has_file(self, order):
        if order.state in {"generated", "uploaded", "done"}:
            return True
        return bool(
            self.env["ir.attachment"].sudo().search_count(
                [("res_model", "=", order._name), ("res_id", "=", order.id)]
            )
        )

    def _acc_practice_started(self, company, config):
        """Payments and statement lines are common to other practices: they only
        count once the student has created a payment mode for this practice."""
        return bool(
            self._scoped_search(
                company, "account.payment.mode", self._acc_since_domain(config)
            )
        )

    def _acc_amount_equal(self, first, second):
        return abs((first or 0.0) - (second or 0.0)) < 0.01

    def _execute_verifier_accounting_practice(self, company, config):
        check = config["check"]
        since = self._acc_since_domain(config)
        minimum = config.get("minimum", 1)
        evidence = {"check": check}
        passed = False

        if check == "payment_modes":
            found = {}
            for spec in config["modes"]:
                modes = self._acc_modes(
                    company,
                    method=spec.get("method"),
                    payment_type=spec.get("payment_type"),
                    name=spec.get("name"),
                )
                found[spec.get("name") or spec.get("method")] = modes.mapped("name")
            evidence["modes"] = found
            passed = all(found.values())

        elif check == "company_bank_account":
            accounts = self._scoped_search(
                company, "res.partner.bank", [("partner_id", "=", company.partner_id.id)]
            )
            expected = config["iban"]
            exact = accounts.filtered(
                lambda account: self._normalize_name(account.acc_number)
                == self._normalize_name(expected)
            )
            close = accounts.filtered(
                lambda account: self._names_match(account.acc_number, expected)
            )
            evidence.update(
                accounts=accounts.mapped("acc_number"), exact_match=bool(exact)
            )
            passed = bool(close)

        elif check == "mandates":
            mandates = self._acc_valid_mandates(company, config)
            evidence["mandates"] = [
                (mandate.partner_id.name, mandate.partner_bank_id.acc_number)
                for mandate in mandates
            ]
            passed = len(mandates) >= minimum

        elif check == "customer_payment_mode":
            dd_modes = self._acc_modes(company, method="sepa_direct_debit")
            partners = self._acc_valid_mandates(company).mapped(
                "partner_id.commercial_partner_id"
            )
            assigned = partners.filtered(
                lambda partner: self._acc_partner_payment_mode(
                    company, partner, "customer_payment_mode_id"
                )
                in dd_modes
            )
            evidence.update(
                mandate_customers=partners.mapped("name"),
                with_direct_debit_mode=assigned.mapped("name"),
            )
            passed = len(assigned) >= minimum

        elif check == "payment_term":
            expected = sorted(
                (float(line["percent"]), int(line["days"])) for line in config["term_lines"]
            )
            terms = self._scoped_search(company, "account.payment.term", []).filtered(
                lambda term: sorted(
                    (line.value_amount, line.nb_days)
                    for line in term.line_ids
                    if line.value == "percent"
                )
                == expected
                and all(line.value == "percent" for line in term.line_ids)
            )
            customers = (
                self.env["res.partner"]
                .sudo()
                .with_company(company)
                .search([("property_payment_term_id", "in", terms.ids)])
                if terms
                else self.env["res.partner"]
            )
            invoices = self._scoped_search(
                company,
                "account.move",
                [
                    ("move_type", "=", "out_invoice"),
                    ("state", "=", "posted"),
                    ("invoice_payment_term_id", "in", terms.ids),
                ],
            )
            evidence.update(
                terms=terms.mapped("name"),
                customers=customers.mapped("name"),
                invoices=invoices.mapped("name"),
            )
            passed = bool(customers or invoices)

        elif check == "sale_invoices":
            dd_modes = self._acc_modes(company, method="sepa_direct_debit")
            mandate_partners = self._acc_valid_mandates(company).mapped(
                "partner_id.commercial_partner_id"
            )
            invoices = self._scoped_search(
                company,
                "account.move",
                [("move_type", "=", "out_invoice"), ("state", "=", "posted")] + since,
            ).filtered(
                lambda move: move.invoice_line_ids.sale_line_ids
                and (
                    move.payment_mode_id in dd_modes
                    or move.commercial_partner_id in mandate_partners
                )
            )
            evidence["invoices"] = [
                (move.name, move.partner_id.name, move.payment_mode_id.name, move.invoice_origin)
                for move in invoices
            ]
            passed = len(invoices) >= minimum

        elif check == "debit_order":
            orders = self._acc_payment_orders(company, "inbound", "sepa_direct_debit", config)
            evidence["orders"] = [
                (order.name, order.state, len(order.payment_line_ids)) for order in orders
            ]
            passed = len(orders) >= minimum

        elif check == "registered_payments":
            payments = self._scoped_search(
                company,
                "account.payment",
                [
                    ("payment_type", "=", "inbound"),
                    ("state", "in", ["in_process", "paid"]),
                    ("payment_order_id", "=", False),
                ]
                + since,
            ).filtered(lambda payment: payment.reconciled_invoice_ids)
            started = self._acc_practice_started(company, config)
            evidence.update(
                practice_started=started,
                payments=[
                    (payment.name, payment.amount, payment.reconciled_invoice_ids.mapped("name"))
                    for payment in payments
                ],
            )
            passed = started and len(payments) >= minimum

        elif check == "bank_statement":
            lines = self._scoped_search(
                company,
                "account.bank.statement.line",
                [("amount", ">", 0), ("is_reconciled", "=", True)] + since,
            )
            started = self._acc_practice_started(company, config)
            evidence.update(
                practice_started=started,
                statement_lines=[(line.payment_ref, line.amount) for line in lines],
            )
            passed = started and len(lines) >= minimum

        elif check == "vendor_payment_mode":
            vendors = self._acc_sct_vendors(company)
            evidence["vendors"] = vendors.mapped("name")
            passed = len(vendors) >= minimum

        elif check == "vendor_bank_accounts":
            vendors = self._acc_sct_vendors(company)
            with_bank = vendors.filtered("bank_ids")
            evidence.update(
                vendors_with_bank=with_bank.mapped("name"),
                vendors_without_bank=(vendors - with_bank).mapped("name"),
            )
            passed = len(with_bank) >= minimum

        elif check == "grouped_vendor_bill":
            bills = self._scoped_search(
                company,
                "account.move",
                [("move_type", "=", "in_invoice"), ("state", "=", "posted")] + since,
            )
            details = {}
            for bill in bills:
                orders = bill.invoice_line_ids.mapped("purchase_line_id.order_id")
                if len(orders) >= 2:
                    details[bill.name] = orders.mapped("name")
            evidence["bills"] = details
            passed = len(details) >= minimum

        elif check == "payment_order":
            orders = self._acc_payment_orders(
                company, "outbound", "sepa_credit_transfer", config
            )
            if config.get("require_file"):
                orders = orders.filtered(self._acc_order_has_file)
            evidence["orders"] = [
                (order.name, order.state, len(order.payment_line_ids)) for order in orders
            ]
            passed = len(orders) >= minimum

        elif check == "payroll_entry":
            entries = self._scoped_search(
                company,
                "account.move",
                [("move_type", "=", "entry"), ("state", "=", "posted")] + since,
            )
            matched = []
            for entry in entries:
                if all(
                    entry.line_ids.filtered(
                        lambda line, spec=spec: self._acc_account_code(company, line.account_id)
                        == spec["account"]
                        and self._acc_amount_equal(line.debit, spec.get("debit", 0.0))
                        and self._acc_amount_equal(line.credit, spec.get("credit", 0.0))
                    )
                    for spec in config["lines"]
                ):
                    matched.append(entry.name)
            evidence["entries"] = matched
            passed = len(matched) >= minimum

        elif check == "payroll_payments":
            lines = self._scoped_search(
                company,
                "account.move.line",
                [("parent_state", "=", "posted"), ("debit", ">", 0)] + since,
            )
            found = {}
            for spec in config["payments"]:
                payments = lines.filtered(
                    lambda line, spec=spec: self._acc_account_code(company, line.account_id)
                    == spec["account"]
                    and self._acc_amount_equal(line.debit, spec["amount"])
                    and line.move_id.line_ids.filtered(
                        lambda other: other.credit > 0
                        and other.account_id.account_type == "asset_cash"
                    )
                )
                found[spec["account"]] = [
                    (
                        line.move_id.name,
                        "statement" if line.move_id.statement_line_id else "entry",
                    )
                    for line in payments
                ]
            evidence["payments"] = found
            passed = all(found.values())

        elif check == "mod303":
            reports = self._scoped_search(
                company,
                "l10n.es.aeat.mod303.report",
                [("state", "in", ["calculated", "done", "posted"])] + since,
            )
            evidence["reports"] = [
                (report.name, report.state, report.year, report.period_type)
                for report in reports
            ]
            passed = len(reports) >= minimum

        else:
            raise ValidationError(_("The accounting check is not supported."))
        return ("passed" if passed else "failed", evidence)
