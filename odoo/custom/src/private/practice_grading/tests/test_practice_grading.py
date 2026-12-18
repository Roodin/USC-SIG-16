# See LICENSE file for full copyright and licensing details.

import base64
import json
from pathlib import Path
from types import SimpleNamespace

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


class TestPracticeGrading(TransactionCase):
    def setUp(self):
        super().setUp()
        company_partner = self.env["res.partner"].create(
            {
                "name": "Student Company",
                "is_company": True,
                "company_id": False,
            }
        )
        self.student_company = self.env["res.company"].create(
            {
                "name": "Student Company",
                "partner_id": company_partner.id,
                "is_student_company": True,
            }
        )
        self.payload = {
            "schema_version": "1.0",
            "name": "Partner Practice",
            "pass_score": 1,
            "criteria": [
                {
                    "id": "partner_created",
                    "name": "Partner created",
                    "weight": 1,
                    "mode": "automatic",
                    "verifier": {
                        "type": "record_exists",
                        "model": "res.partner",
                        "domain": [["name", "=", "Practice Partner"]],
                    },
                },
                {
                    "id": "explanation",
                    "name": "Explanation",
                    "weight": 1,
                    "mode": "manual",
                },
            ],
        }

    def _import_rubric(self, payload=None):
        content = json.dumps(payload or self.payload).encode("utf-8")
        wizard = self.env["practice.rubric.import.wizard"].create(
            {
                "rubric_file": base64.b64encode(content),
                "rubric_filename": "rubric.json",
            }
        )
        action = wizard.action_import()
        return self.env["practice.rubric"].browse(action["res_id"])

    def test_import_creates_draft_rubric(self):
        rubric = self._import_rubric()
        self.assertEqual(rubric.state, "draft")
        self.assertEqual(rubric.total_weight, 2)
        self.assertEqual(len(rubric.criterion_ids), 2)

    def test_import_accepts_rubric_metadata_and_declared_total(self):
        payload = dict(self.payload)
        payload.update(
            {
                "evaluation_scope": "Sales workflow setup",
                "notes": "Check the submitted practice database.",
                "total_weight": 2,
            }
        )
        rubric = self._import_rubric(payload)
        self.assertEqual(rubric.evaluation_scope, payload["evaluation_scope"])
        self.assertEqual(rubric.notes, payload["notes"])
        self.assertEqual(rubric.total_weight, payload["total_weight"])

    def test_import_rejects_incorrect_declared_total(self):
        payload = dict(self.payload)
        payload["total_weight"] = 3
        with self.assertRaisesRegex(ValidationError, "total weight must match"):
            self.env["practice.rubric"].validate_import_payload(payload)

    def test_import_accepts_schema_1_1_scope_and_notes(self):
        payload = dict(self.payload)
        payload.update(
            {
                "schema_version": "1.1",
                "evaluation_scope": {
                    "company": "assigned_student_company",
                    "records": "student_database",
                    "exclude_demo_data": True,
                },
                "notes": ["Only completed operations count."],
                "total_weight": 2,
            }
        )
        rubric = self._import_rubric(payload)
        self.assertEqual(rubric.schema_version, "1.1")
        self.assertEqual(rubric.evaluation_scope, payload["evaluation_scope"])
        self.assertEqual(rubric.notes, payload["notes"])

    def test_schema_1_1_accepts_all_rubric_verifiers(self):
        verifiers = [
            {"type": "workflow_linked", "workflow": "replenishment_purchase", "product_name": "Televisión", "required_purchase_state": ["purchase", "done"]},
            {"type": "workflow_linked", "workflow": "purchase_receipt_done", "product_name": "Televisión", "purchase_origin": "replenishment"},
            {"type": "hierarchical_locations", "parent_kind": "warehouse_stock", "pasillos": ["P1"], "estanterias": ["I"], "columnas": ["C1"], "alturas": ["A1"], "usage": "internal", "expected_leaf_count": 1},
            {"type": "hierarchical_locations", "parent_kind": "warehouse_stock", "usage": "internal", "expected_tree": {"P1": {"I": {"C1": {"A1": True, "A2": True, "A3": True}}}}, "minimum_leaf_matches": 2},
            {"type": "putaway_rule", "product_name": "Televisión", "target_path": "P1/I/C1/A1"},
            {"type": "stock_move_destination", "product_name": "Televisión", "quantity": 4, "destination_path": "P1/I/C1/A1", "state": "done", "picking_type": "incoming"},
            {"type": "serial_receipt", "product_code": "W40-MSI-SER", "minimum_serials": 6, "unique": True, "state": "done", "destination_path": "P1/I/C1/A1"},
            {"type": "serial_delivery", "product_code": "W40-MSI-SER", "quantity": 2, "require_distinct": True, "require_related_sale": True},
            {"type": "supplier_offer", "product_name": "Televisión", "vendor_ref": "PROV-W40-A", "price": 490, "min_qty": 1, "delay": 5},
            {"type": "linked_purchase_receipt", "product_name": "Televisión", "vendor_ref": "PROV-W40-B", "qty": 12, "unit_price": 455, "receipt_state": "done"},
            {"type": "linked_return", "product_code": "W40-MSI-SER", "quantity": 1, "state": "done", "original_sale_qty": 2},
            {"type": "return_same_serial", "product_code": "W40-MSI-SER", "returned_quantity": 1, "must_match_original_delivery": True, "internal_destination": True},
            {"type": "product_removal_configuration", "product_code": "W40-FIFO", "tracking": "lot", "removal_strategy": "fifo"},
            {"type": "sequenced_lot_receipts", "product_code": "W40-FIFO", "lots": [{"name": "W40-FIFO-A", "qty": 8}, {"name": "W40-FIFO-B", "qty": 10}]},
            {"type": "lot_delivery_split", "product_code": "W40-FIFO", "qty_total": 12, "lot_quantities": {"W40-FIFO-A": 8, "W40-FIFO-B": 4}, "require_related_sale": True, "state": "done"},
            {"type": "fefo_receipts_and_dates", "product_code": "W40-FEFO", "lots": [{"name": "W40-FEFO-A", "qty": 10}, {"name": "W40-FEFO-B", "qty": 10}], "date_order": "B_before_A", "arrival_order": "A_before_B", "removal_dates_must_be_future": True},
            {"type": "service_project_practice", "practice": "hourly", "check": "invoice", "product_name": "Hourly service", "project_name": "Service project"},
            {"type": "sales_pricelist_practice", "check": "products"},
        ]
        payload = {
            "schema_version": "1.1",
            "name": "W40 verifier contract",
            "evaluation_scope": {
                "company": "assigned_student_company",
                "records": "student_database",
                "exclude_demo_data": True,
            },
            "notes": [],
            "total_weight": len(verifiers),
            "criteria": [
                {
                    "id": "verifier_%02d" % index,
                    "name": verifier["type"],
                    "weight": 1,
                    "mode": "automatic",
                    "verifier": verifier,
                }
                for index, verifier in enumerate(verifiers, start=1)
            ],
        }
        self.env["practice.rubric"].validate_import_payload(payload)

    def test_names_match_tolerates_case_accents_and_small_typos(self):
        run = self.env["practice.grading.run"]
        for actual, expected in (
            ("revisiones seguridad movil", "Revisiones seguridad móvil"),
            ("Revisiones seguridad móvil.", "Revisiones seguridad móvil"),
            ("Eliminación de virus y troyanoss", "Eliminación de virus y troyanos"),
            ("Tareas por horasss", "Tareas por horas"),
            ("Buscar materialea", "Buscar materiales"),
        ):
            self.assertTrue(run._names_match(actual, expected), actual)
        for actual, expected in (
            ("Sesión práctica uso seguro móvil", "Sesión práctica para uso seguro del móvil"),
            ("Revisiones seguridad móvil importe fijo", "Revisiones seguridad móvil"),
            ("Ratones", "Ratón"),
            ("TV2", "TV"),
        ):
            self.assertFalse(run._names_match(actual, expected), actual)

    def test_name_tolerant_fields_must_match_text_equalities(self):
        payload = dict(self.payload)
        payload["criteria"] = [
            {
                "id": "tolerant",
                "name": "Tolerant",
                "weight": 1,
                "mode": "automatic",
                "verifier": {
                    "type": "record_exists",
                    "model": "res.partner",
                    "domain": [["name", "=", "Azure"]],
                    "name_tolerant_fields": ["email"],
                },
            }
        ]
        payload["total_weight"] = 1
        with self.assertRaisesRegex(ValidationError, "name_tolerant_fields"):
            self.env["practice.rubric"].validate_import_payload(payload)
        payload["criteria"][0]["verifier"]["name_tolerant_fields"] = ["name"]
        self.env["practice.rubric"].validate_import_payload(payload)

    def test_hourly_service_practice_requires_product_and_project_names(self):
        payload = dict(self.payload)
        payload["criteria"] = [
            {
                "id": "hourly_invoice",
                "name": "Hourly invoice",
                "weight": 1,
                "mode": "automatic",
                "verifier": {
                    "type": "service_project_practice",
                    "practice": "hourly",
                    "check": "invoice",
                },
            }
        ]
        payload["total_weight"] = 1
        with self.assertRaisesRegex(ValidationError, "require product_name and project_name"):
            self.env["practice.rubric"].validate_import_payload(payload)

    def test_composite_verifier_dispatches_without_matching_records(self):
        rubric = self._import_rubric()
        run = self.env["practice.grading.run"].create(
            {
                "rubric_id": rubric.id,
                "company_ids": [(6, 0, self.student_company.ids)],
            }
        )
        criterion = SimpleNamespace(
            id=rubric.criterion_ids[0].id,
            mode="automatic",
            verifier_type="stock_move_destination",
            verifier_config={
                "type": "stock_move_destination",
                "product_code": "W40-DOES-NOT-EXIST",
                "quantity": 4,
                "destination_path": "P1/D/C2/A1",
                "state": "done",
                "picking_type": "incoming",
            },
            weight=4,
        )
        result = run._evaluate_criterion(self.student_company, criterion)
        self.assertEqual(result["status"], "failed")

    def test_location_tree_requires_minimum_expected_leaves_only(self):
        warehouse = self.env["stock.warehouse"].create(
            {
                "name": "Practice Warehouse",
                "code": "PWH",
                "company_id": self.student_company.id,
            }
        )
        location_model = self.env["stock.location"]

        def create_path(parts):
            parent = warehouse.lot_stock_id
            for part in parts:
                parent = location_model.create(
                    {
                        "name": part,
                        "location_id": parent.id,
                        "usage": "internal",
                        "company_id": self.student_company.id,
                    }
                )

        create_path(("P1", "I", "C1", "A1"))
        create_path(("P1", "I", "C1", "A2"))
        create_path(("P2",))
        run = self.env["practice.grading.run"].new()
        config = {
            "parent_kind": "warehouse_stock",
            "usage": "internal",
            "expected_tree": {
                "P1": {"I": {"C1": {"A1": True, "A2": True, "A3": True}}}
            },
            "minimum_leaf_matches": 2,
        }

        status, evidence = run._execute_verifier_hierarchical_locations(
            self.student_company, config
        )
        self.assertEqual(status, "passed")
        self.assertEqual(evidence["minimum_leaf_matches"], 2)
        self.assertEqual(evidence["found_leaf_count"], 3)
        self.assertEqual(len(evidence["paths"]), 2)

        config["minimum_leaf_matches"] = 3
        status, _evidence = run._execute_verifier_hierarchical_locations(
            self.student_company, config
        )
        self.assertEqual(status, "failed")

    def test_import_rejects_unavailable_model(self):
        payload = dict(self.payload)
        payload["criteria"] = [dict(self.payload["criteria"][0])]
        payload["criteria"][0]["verifier"] = dict(payload["criteria"][0]["verifier"])
        payload["criteria"][0]["verifier"]["model"] = "invalid.model"
        with self.assertRaises(ValidationError):
            self.env["practice.rubric"].validate_import_payload(payload)

    def test_run_keeps_company_evidence_separate(self):
        self.env["res.partner"].create(
            {"name": "Practice Partner", "company_id": self.student_company.id}
        )
        rubric = self._import_rubric()
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {"rubric_id": rubric.id, "company_ids": [(6, 0, self.student_company.ids)]}
        )
        run.action_run()
        automatic_result = run.result_ids.filtered(
            lambda result: result.criterion_id.external_id == "partner_created"
        )
        self.assertEqual(automatic_result.status, "passed")
        self.assertEqual(automatic_result.automatic_points, 1)
        self.assertEqual(automatic_result.evidence["record_ids"], [
            self.env["res.partner"].search(
                [
                    ("name", "=", "Practice Partner"),
                    ("company_id", "=", self.student_company.id),
                ]
            ).id
        ])

    def test_completed_run_can_be_repeated_until_locked(self):
        rubric = self._import_rubric()
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {"rubric_id": rubric.id, "company_ids": [(6, 0, self.student_company.ids)]}
        )

        run.action_run()
        first_result_ids = set(run.result_ids.ids)
        self.assertEqual(run.state, "done")
        self.assertEqual(
            len(
                run.message_ids.filtered(
                    lambda message: "Evaluation executed on" in message.body
                )
            ),
            1,
        )

        self.env["res.partner"].create(
            {"name": "Practice Partner", "company_id": self.student_company.id}
        )
        run.action_run()

        self.assertFalse(first_result_ids.intersection(run.result_ids.ids))
        self.assertEqual(
            run.result_ids.filtered(
                lambda result: result.criterion_id.external_id == "partner_created"
            ).status,
            "passed",
        )
        execution_messages = run.message_ids.filtered(
            lambda message: "Evaluation executed on" in message.body
        )
        self.assertEqual(len(execution_messages), 2)

        run.action_lock()
        self.assertTrue(run.locked)
        with self.assertRaisesRegex(ValidationError, "Locked grading runs"):
            run.action_run()

    def test_student_only_sees_published_company_evaluations(self):
        rubric = self._import_rubric()
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {"rubric_id": rubric.id, "company_ids": [(6, 0, self.student_company.ids)]}
        )
        run.action_run()
        student_group = self.env.ref(
            "practice_grading.group_practice_grading_student"
        )
        student = self.env["res.users"].with_context(no_reset_password=True).create(
            {
                "name": "Practice Student",
                "login": "practice.student",
                "email": "practice.student@example.com",
                "company_id": self.student_company.id,
                "company_ids": [(6, 0, self.student_company.ids)],
                "group_ids": [(6, 0, student_group.ids)],
            }
        )
        manager_group = self.env.ref(
            "practice_grading.group_practice_grading_manager"
        )
        manager = self.env["res.users"].with_context(no_reset_password=True).create(
            {
                "name": "Practice Grading Manager",
                "login": "practice.grading.manager",
                "email": "practice.grading.manager@example.com",
                "company_id": self.student_company.id,
                "company_ids": [(6, 0, self.student_company.ids)],
                "group_ids": [
                    (6, 0, (manager_group | self.env.ref("base.group_user")).ids)
                ],
            }
        )

        student_runs = self.env["practice.grading.run"].with_user(student)
        student_results = self.env["practice.grading.result"].with_user(student)
        manager_run = run.with_user(manager)
        self.assertEqual(student_runs.search_count([]), 0)
        self.assertEqual(student_results.search_count([]), 0)

        manager_run.action_publish()
        self.assertEqual(student_runs.search_count([]), 1)
        self.assertEqual(student_results.search_count([]), 1)
        visible_results = student_results.search([])
        self.assertEqual(visible_results.mapped("criterion_name"), ["Partner created"])
        student_run = student_runs.browse(run.id)
        summary = run.summary_ids.filtered(
            lambda summary: summary.company_id == self.student_company
        )
        self.assertEqual(student_run.my_final_score, summary.final_score)
        result_action = student_run.action_view_my_results()
        self.assertIn(("company_id", "in", self.student_company.ids), result_action["domain"])
        self.assertIn(("criterion_mode", "=", "automatic"), result_action["domain"])
        self.assertEqual(result_action["view_mode"], "list")

        manager_run.action_unpublish()
        self.assertEqual(student_runs.search_count([]), 0)
        self.assertEqual(student_results.search_count([]), 0)

        manager_run.action_publish()
        manager_run.action_run()
        self.assertEqual(run.publication_state, "unpublished")
        self.assertEqual(student_runs.search_count([]), 0)

    def test_w42_rubric_is_automatic_and_runs(self):
        rubric_path = (
            Path(__file__).parents[1]
            / "examples"
            / "projects-services-w42-v1.json"
        )
        payload = json.loads(rubric_path.read_text(encoding="utf-8"))
        self.assertEqual(
            sum(criterion["weight"] for criterion in payload["criteria"]), 100
        )
        self.assertTrue(
            all(criterion["mode"] == "automatic" for criterion in payload["criteria"])
        )

        rubric = self._import_rubric(payload)
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {
                "rubric_id": rubric.id,
                "company_ids": [(6, 0, self.student_company.ids)],
            }
        )
        run.action_run()

        self.assertEqual(len(run.result_ids), len(payload["criteria"]))
        self.assertNotIn("manual_review", run.result_ids.mapped("status"))
        errors = run.result_ids.filtered(lambda result: result.status == "error")
        self.assertFalse(
            errors,
            json.dumps(
                [
                    {"criterion": result.criterion_name, "evidence": result.evidence}
                    for result in errors
                ],
                ensure_ascii=False,
            ),
        )

    def test_w40_replenishment_rubric_is_automatic_and_runs(self):
        rubric_path = (
            Path(__file__).parents[1] / "examples" / "replenishment-w40-ii-v3.1.json"
        )
        payload = json.loads(rubric_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], "3.1")
        rubric = self._import_rubric(payload)
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {
                "rubric_id": rubric.id,
                "company_ids": [(6, 0, self.student_company.ids)],
            }
        )
        run.action_run()
        self.assertEqual(len(run.result_ids), len(payload["criteria"]))
        self.assertFalse(
            run.result_ids.filtered(lambda result: result.status == "error")
        )

    def test_w44_manufacturing_rubric_is_automatic_and_runs(self):
        rubric_path = Path(__file__).parents[1] / "examples" / "manufacturing-w44-v1.json"
        payload = json.loads(rubric_path.read_text(encoding="utf-8"))
        self.assertEqual(
            sum(criterion["weight"] for criterion in payload["criteria"]), 100
        )
        rubric = self._import_rubric(payload)
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {
                "rubric_id": rubric.id,
                "company_ids": [(6, 0, self.student_company.ids)],
            }
        )
        run.action_run()
        self.assertEqual(len(run.result_ids), len(payload["criteria"]))
        errors = run.result_ids.filtered(lambda result: result.status == "error")
        self.assertFalse(
            errors,
            json.dumps(
                [{"criterion": r.criterion_name, "evidence": r.evidence} for r in errors],
                ensure_ascii=False,
            ),
        )

    def test_w45_accounting_rubric_validates_and_runs(self):
        rubric_path = Path(__file__).parents[1] / "examples" / "accounting-w45-v1.json"
        payload = json.loads(rubric_path.read_text(encoding="utf-8"))
        self.assertEqual(
            sum(criterion["weight"] for criterion in payload["criteria"]), 100
        )
        if "account.payment.order" not in self.env or "account.banking.mandate" not in self.env:
            with self.assertRaisesRegex(ValidationError, "requires the model"):
                self._import_rubric(payload)
            return
        rubric = self._import_rubric(payload)
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {"rubric_id": rubric.id, "company_ids": [(6, 0, self.student_company.ids)]}
        )
        run.action_run()
        errors = run.result_ids.filtered(lambda result: result.status == "error")
        self.assertFalse(errors, errors.mapped("evidence"))

    def test_accounting_verifier_rejects_invalid_configuration(self):
        rubric = self.env["practice.rubric"]
        base = {"type": "accounting_practice"}
        for verifier in (
            {"check": "unknown"},
            {"check": "payroll_entry", "lines": []},
            {"check": "payroll_entry", "lines": [{"account": "640000", "debit": 1, "credit": 1}]},
            {"check": "payroll_payments", "payments": [{"account": "465000"}]},
            {"check": "payment_term", "term_lines": [{"percent": 50}]},
            {"check": "company_bank_account"},
            {"check": "grouped_vendor_bill", "since": "13/11/2026"},
            {"check": "grouped_vendor_bill", "minimum": 0},
        ):
            with self.assertRaises(ValidationError, msg=verifier):
                rubric._validate_verifier_payload(dict(base, **verifier))
        rubric._validate_verifier_payload(
            dict(base, check="grouped_vendor_bill", since="2026-11-13", minimum=2)
        )

    def test_accounting_payroll_term_and_bank_checks(self):
        company = self.student_company
        run = self.env["practice.grading.run"]
        Account = self.env["account.account"].with_company(company)

        def account(code, account_type):
            return Account.create(
                {
                    "name": "W45 %s" % code,
                    "code": code,
                    "account_type": account_type,
                    "company_ids": [(6, 0, company.ids)],
                }
            )

        accounts = {
            "640000": account("640000", "expense"),
            "642000": account("642000", "expense"),
            "476000": account("476000", "liability_current"),
            "475100": account("475100", "liability_current"),
            "465000": account("465000", "liability_current"),
            "572000": account("572000", "asset_cash"),
        }
        journal = self.env["account.journal"].with_company(company).create(
            {"name": "W45 Varios", "code": "W45V", "type": "general", "company_id": company.id}
        )

        def entry(lines):
            move = self.env["account.move"].with_company(company).create(
                {
                    "journal_id": journal.id,
                    "company_id": company.id,
                    "line_ids": [
                        (0, 0, {"account_id": accounts[code].id, "debit": debit, "credit": credit, "name": code})
                        for code, debit, credit in lines
                    ],
                }
            )
            move.action_post()
            return move

        payroll_config = {
            "check": "payroll_entry",
            "lines": [
                {"account": "640000", "debit": 5000},
                {"account": "642000", "debit": 1200},
                {"account": "476000", "credit": 1550},
                {"account": "475100", "credit": 500},
                {"account": "465000", "credit": 4150},
            ],
        }
        payments_config = {
            "check": "payroll_payments",
            "payments": [
                {"account": "465000", "amount": 4150},
                {"account": "476000", "amount": 1550},
            ],
        }
        self.assertEqual(run._execute_verifier_accounting_practice(company, payroll_config)[0], "failed")
        entry([("640000", 5000, 0), ("642000", 1200, 0), ("476000", 0, 1550), ("475100", 0, 500), ("465000", 0, 4150)])
        self.assertEqual(run._execute_verifier_accounting_practice(company, payroll_config)[0], "passed")
        entry([("465000", 4150, 0), ("572000", 0, 4150)])
        self.assertEqual(run._execute_verifier_accounting_practice(company, payments_config)[0], "failed")
        entry([("476000", 1550, 0), ("572000", 0, 1550)])
        status, evidence = run._execute_verifier_accounting_practice(company, payments_config)
        self.assertEqual(status, "passed", evidence)

        term_config = {
            "check": "payment_term",
            "term_lines": [{"percent": 50, "days": 30}, {"percent": 50, "days": 60}],
        }
        Term = self.env["account.payment.term"]
        wrong = Term.create(
            {
                "name": "50/30 50/45",
                "company_id": company.id,
                "line_ids": [
                    (0, 0, {"value": "percent", "value_amount": 50, "nb_days": 30}),
                    (0, 0, {"value": "percent", "value_amount": 50, "nb_days": 45}),
                ],
            }
        )
        right = Term.create(
            {
                "name": "50/30 50/60",
                "company_id": company.id,
                "line_ids": [
                    (0, 0, {"value": "percent", "value_amount": 50, "nb_days": 30}),
                    (0, 0, {"value": "percent", "value_amount": 50, "nb_days": 60}),
                ],
            }
        )
        customer = self.env["res.partner"].create({"name": "Cliente W45"})
        customer.with_company(company).property_payment_term_id = wrong
        self.assertEqual(run._execute_verifier_accounting_practice(company, term_config)[0], "failed")
        customer.with_company(company).property_payment_term_id = right
        self.assertEqual(run._execute_verifier_accounting_practice(company, term_config)[0], "passed")

        bank_config = {"check": "company_bank_account", "iban": "ES9820381234567890123456"}
        bank = self.env["res.partner.bank"].create(
            {"partner_id": company.partner_id.id, "acc_number": "ES98 0000 0000 0000 0000 0000"}
        )
        self.assertEqual(run._execute_verifier_accounting_practice(company, bank_config)[0], "failed")
        bank.acc_number = "ES98 2038 1234 5678 9012 3457"
        status, evidence = run._execute_verifier_accounting_practice(company, bank_config)
        self.assertEqual(status, "passed")
        self.assertFalse(evidence["exact_match"])

    def test_manufacturing_bom_converts_only_equivalent_units(self):
        gram = self.env.ref("uom.product_uom_gram")
        kilogram = self.env.ref("uom.product_uom_kgm")
        unit = self.env.ref("uom.product_uom_unit")
        custom_gram = self.env["uom.uom"].create(
            {"name": "Gramos W44", "relative_factor": 1, "relative_uom_id": gram.id}
        )

        def template(name, uom):
            return self.env["product.template"].create(
                {
                    "name": name,
                    "company_id": self.student_company.id,
                    "is_storable": True,
                    "uom_id": uom.id,
                }
            )

        candle = template("Vela aromatica de lavanda", unit)
        wax = template("Cera natural (g)", custom_gram)
        wick = template("Mecha", unit)
        bom = self.env["mrp.bom"].create(
            {
                "product_tmpl_id": candle.id,
                "company_id": self.student_company.id,
                "product_qty": 2,
                "bom_line_ids": [
                    (0, 0, {"product_id": wax.product_variant_id.id, "product_qty": 0.4, "product_uom_id": kilogram.id}),
                    (0, 0, {"product_id": wick.product_variant_id.id, "product_qty": 2, "product_uom_id": unit.id}),
                ],
            }
        )
        config = {
            "check": "bom",
            "product": "Vela Aromática de Lavanda",
            "components": [
                {"name": "Cera natural", "qty": 200, "uom": "uom.product_uom_gram"},
                {"name": "Mecha", "qty": 1},
            ],
        }
        run = self.env["practice.grading.run"]
        status, evidence = run._execute_verifier_manufacturing_practice(
            self.student_company, config
        )
        self.assertEqual(status, "passed", evidence)
        bom.bom_line_ids[0].write({"product_qty": 400, "product_uom_id": unit.id})
        status, evidence = run._execute_verifier_manufacturing_practice(
            self.student_company, config
        )
        self.assertEqual(status, "failed", evidence)

    def test_w40_tariffs_rubric_is_automatic_and_runs(self):
        rubric_path = Path(__file__).parents[1] / "examples" / "tariffs-w40-iii-v2.json"
        payload = json.loads(rubric_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], "2.0")
        self.assertEqual(
            sum(criterion["weight"] for criterion in payload["criteria"]), 100
        )
        self.assertTrue(
            all(criterion["mode"] == "automatic" for criterion in payload["criteria"])
        )

        rubric = self._import_rubric(payload)
        rubric.action_approve()
        run = self.env["practice.grading.run"].create(
            {
                "rubric_id": rubric.id,
                "company_ids": [(6, 0, self.student_company.ids)],
            }
        )
        run.action_run()

        self.assertEqual(len(run.result_ids), len(payload["criteria"]))
        errors = run.result_ids.filtered(lambda result: result.status == "error")
        self.assertFalse(
            errors,
            json.dumps(
                [
                    {"criterion": result.criterion_name, "evidence": result.evidence}
                    for result in errors
                ],
                ensure_ascii=False,
            ),
        )

    def test_product_aliases_are_opt_in_and_ambiguous_matches_need_review(self):
        run = self.env["practice.grading.run"].new()
        mouse = self.env["product.template"].create(
            {
                "name": "Mouse",
                "company_id": self.student_company.id,
                "sale_ok": True,
            }
        )
        legacy_match = run._find_products(
            self.student_company, {"product_name": "Ratón"}
        )
        alias_match = run._find_products(
            self.student_company,
            {"product_name": "Ratón", "product_aliases": {"Ratón": ["Mouse"]}},
        )
        self.assertFalse(legacy_match)
        self.assertEqual(alias_match.mapped("product_tmpl_id"), mouse)

        service = self.env["product.template"].create(
            {
                "name": "Service Alias",
                "type": "service",
                "company_id": self.student_company.id,
            }
        )
        self.assertEqual(
            run._w42_products(
                self.student_company, "Canonical Service", ["Service Alias"]
            ),
            service,
        )
        television = self.env["product.template"].create(
            {
                "name": "Televisión Samsung UE49JU6800",
                "company_id": self.student_company.id,
                "sale_ok": True,
            }
        )
        laptop = self.env["product.template"].create(
            {
                "name": "Portátil MSI Titan 18 HX AI",
                "company_id": self.student_company.id,
                "sale_ok": True,
            }
        )
        self.assertEqual(
            run._find_product_templates(
                self.student_company,
                "Televisión",
                ["TV", "Televisor"],
            ),
            television,
        )
        self.assertEqual(
            run._find_product_templates(
                self.student_company,
                "Portátil MSI",
                ["Laptop MSI", "MSI Notebook"],
            ),
            laptop,
        )

        second_mouse = self.env["product.template"].create(
            {
                "name": "Pointing Mouse",
                "company_id": self.student_company.id,
                "sale_ok": True,
            }
        )
        criterion = SimpleNamespace(
            verifier_type="sales_pricelist_practice",
            verifier_config={
                "check": "products",
                "product_aliases": {
                    "Ratón": ["Mouse", "Pointing Mouse"],
                },
            },
        )
        status, evidence = run._execute_verifier(self.student_company, criterion)
        self.assertEqual(status, "manual_review")
        self.assertEqual(
            set(evidence["record_ids"]), {mouse.id, second_mouse.id}
        )

    def test_sales_pricelist_verifier_checks_rules_and_confirmed_order(self):
        category = self.env["product.category"].create({"name": "Accesorios"})
        product_names = ("Televisión", "Portátil MSI", "Ratón", "Teclado")
        actual_names = {
            "Televisión": "Televisión Samsung UE49JU6800",
            "Portátil MSI": "Portátil MSI Titan 18 HX AI",
            "Ratón": "Mouse",
            "Teclado": "Keyboard",
        }
        templates = {}
        for name in product_names:
            values = {
                "name": actual_names.get(name, name),
                "company_id": self.student_company.id,
                "sale_ok": True,
                "list_price": 10,
            }
            if name in {"Ratón", "Teclado"}:
                values["categ_id"] = category.id
            templates[name] = self.env["product.template"].create(values)

        baseline = self.env["product.pricelist"].create(
            {
                "name": "W40 Test Baseline",
                "company_id": self.student_company.id,
                "currency_id": self.student_company.currency_id.id,
            }
        )
        customer = self.env["res.partner"].create(
            {
                "name": "W40 Test Customer",
                "company_id": self.student_company.id,
                "customer_rank": 1,
            }
        )
        customer.with_company(self.student_company).write(
            {"property_product_pricelist": baseline.id}
        )
        for name, price in zip(product_names, (950, 1300, 30, 40)):
            self.env["product.pricelist.item"].create(
                {
                    "pricelist_id": baseline.id,
                    "applied_on": "1_product",
                    "product_tmpl_id": templates[name].id,
                    "compute_price": "fixed",
                    "fixed_price": price,
                    "min_quantity": 1,
                }
            )

        discount_list = self.env["product.pricelist"].create(
            {
                "name": "Tarifa descuentos",
                "company_id": self.student_company.id,
                "currency_id": self.student_company.currency_id.id,
            }
        )
        self.env["product.pricelist.item"].create(
            [
                {
                    "pricelist_id": discount_list.id,
                    "applied_on": "1_product",
                    "product_tmpl_id": templates["Televisión"].id,
                    "compute_price": "percentage",
                    "base": "pricelist",
                    "base_pricelist_id": baseline.id,
                    "percent_price": 20,
                },
                {
                    "pricelist_id": discount_list.id,
                    "applied_on": "2_product_category",
                    "categ_id": category.id,
                    "compute_price": "percentage",
                    "base": "pricelist",
                    "base_pricelist_id": baseline.id,
                    "percent_price": 10,
                },
            ]
        )
        discounted_customer = self.env["res.partner"].create(
            {
                "name": "Cliente descuentos W40 II Test",
                "company_id": self.student_company.id,
                "customer_rank": 1,
            }
        )
        discounted_customer.with_company(self.student_company).write(
            {"property_product_pricelist": discount_list.id}
        )
        run = self.env["practice.grading.run"].new()
        existing_customers, _baseline_lists = run._sales_practice_default_pricelist(
            self.student_company
        )
        for existing_customer in existing_customers:
            existing_customer.with_company(self.student_company).write(
                {"property_product_pricelist": baseline.id}
            )

        def create_confirmed_order(partner, pricelist, line_data):
            order = self.env["sale.order"].create(
                {
                    "company_id": self.student_company.id,
                    "partner_id": partner.id,
                    "pricelist_id": pricelist.id,
                    "order_line": [
                        (
                            0,
                            0,
                            {
                                "product_id": templates[name].product_variant_id.id,
                                "product_uom_qty": quantity,
                                "price_unit": price,
                            },
                        )
                        for name, quantity, price in line_data
                    ],
                }
            )
            order.action_confirm()
            return order

        create_confirmed_order(
            customer,
            baseline,
            [
                ("Televisión", 2, 950),
                ("Portátil MSI", 1, 1300),
                ("Ratón", 3, 30),
                ("Teclado", 2, 40),
            ],
        )
        create_confirmed_order(
            discounted_customer,
            discount_list,
            [
                ("Televisión", 2, 760),
                ("Portátil MSI", 1, 1300),
                ("Ratón", 3, 27),
                ("Teclado", 2, 36),
            ],
        )
        create_confirmed_order(
            discounted_customer,
            discount_list,
            [
                ("Televisión", 1, 760),
                ("Portátil MSI", 2, 1300),
                ("Ratón", 5, 27),
                ("Teclado", 5, 36),
            ],
        )
        volume_list = self.env["product.pricelist"].create(
            {
                "name": "Tarifa volumen W40 III",
                "company_id": self.student_company.id,
                "currency_id": self.student_company.currency_id.id,
            }
        )
        self.env["product.pricelist.item"].create(
            {
                "pricelist_id": volume_list.id,
                "applied_on": "3_global",
                "compute_price": "formula",
                "base": "pricelist",
                "base_pricelist_id": baseline.id,
            }
        )
        self.env["product.pricelist.item"].create(
            {
                "pricelist_id": volume_list.id,
                "applied_on": "1_product",
                "product_tmpl_id": templates["Ratón"].id,
                "compute_price": "fixed",
                "fixed_price": 24,
                "min_quantity": 10,
            }
        )
        create_confirmed_order(
            customer, volume_list, [("Ratón", 10, 24)]
        )
        order_diagnostics = [
            {
                "state": order.state,
                "partner_id": order.partner_id.id,
                "pricelist_id": order.pricelist_id.id,
                "partner_pricelist_id": order.partner_id.commercial_partner_id.with_company(
                    self.student_company
                ).property_product_pricelist.id,
                "untaxed": order.amount_untaxed,
                "lines": [
                    (
                        line.product_id.product_tmpl_id.name,
                        line.product_uom_qty,
                        line.price_unit,
                    )
                    for line in order.order_line.filtered(
                        lambda sale_line: not sale_line.display_type
                    )
                ],
            }
            for order in self.env["sale.order"].search(
                [("company_id", "=", self.student_company.id)]
            )
        ]
        product_aliases = {
            "Televisión": ["TV", "Televisor"],
            "Portátil MSI": ["Laptop MSI", "MSI Notebook"],
            "Ratón": ["Mouse"],
            "Teclado": ["Keyboard"],
        }

        for check in (
            "products",
            "default_prices",
            "discount_rules",
            "discount_customer",
            "default_order",
            "discount_order",
            "priority_order",
            "volume_rule",
            "volume_order",
        ):
            status, evidence = run._execute_verifier_sales_pricelist_practice(
                self.student_company,
                {"check": check, "product_aliases": product_aliases},
            )
            self.assertEqual(
                status,
                "passed",
                f"{check}: {evidence}; orders: {order_diagnostics}",
            )
        # Equivalent student variants must also pass: a discount customer whose
        # rank is still zero (orders not invoiced yet), a formula discount over
        # the base pricelist and no global rule in the volume pricelist.
        def assert_checks_pass(*checks):
            for check in checks:
                status, evidence = run._execute_verifier_sales_pricelist_practice(
                    self.student_company,
                    {"check": check, "product_aliases": product_aliases},
                )
                self.assertEqual(status, "passed", f"{check}: {evidence}")

        discounted_customer.customer_rank = 0
        assert_checks_pass(
            "default_prices", "discount_customer", "discount_order", "priority_order"
        )
        discount_list.item_ids.filtered(
            lambda item: item.applied_on == "1_product"
        ).write({"compute_price": "formula", "price_discount": 20})
        assert_checks_pass("discount_rules")
        volume_list.item_ids.filtered(
            lambda item: item.applied_on == "3_global"
        ).unlink()
        assert_checks_pass("volume_rule")
