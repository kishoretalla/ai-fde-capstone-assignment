import unittest
from pathlib import Path
from unittest.mock import patch

from northstar_harness import NorthstarHarness
from shacl_guardrails import validate_actions, validate_credit_preview
from rdflib import Graph, Literal, Namespace
from rdflib.namespace import RDF, SH


class ShaclGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.shipment = {
            "account_id": "ACC-1",
            "shipment_status": "DELIVERED",
            "subrogation_open": "false",
            "order_value_usd": "1650",
        }
        self.account = {
            "account_id": "ACC-1",
            "account_status": "ACTIVE",
            "licence_status": "ACTIVE",
            "verified_ship_to_address": "Verified address",
        }
        self.product = {"is_controlled": "false", "regulatory_category": "General"}
        self.lot = {"lot_status": "RELEASED"}
        self.excursion = {"disposition": "WITHIN_STABILITY"}

    def validate(self, actions, **changes):
        facts = {
            "shipment": self.shipment,
            "account": self.account,
            "product": self.product,
            "lot": self.lot,
            "excursion": self.excursion,
            "understanding": {},
        }
        facts.update(changes)
        return validate_actions(actions, **facts)

    def test_allowed_credit_and_status(self):
        result = self.validate(["issue_credit_memo", "provide_status_or_info"])
        self.assertTrue(result["conforms"])
        self.assertEqual(result["violations"], [])

    def test_action_vocabulary_is_complete(self):
        from ticket_understanding import ACTIONS

        for action in ACTIONS:
            with self.subTest(action=action):
                result = self.validate([action])
                messages = [item["message"] for item in result["violations"]]
                self.assertNotIn("Unknown or missing action.", messages)

    def test_missing_shipment_and_recalled_lot_fail_closed(self):
        missing = self.validate(["create_reshipment"], shipment=None)
        recalled = self.validate(
            ["create_reshipment"], lot={"lot_status": "RECALL"}
        )
        self.assertFalse(missing["conforms"])
        self.assertFalse(recalled["conforms"])
        self.assertEqual(missing["violations"][0]["action"], "create_reshipment")

    def test_controlled_reroute_requires_verified_destination(self):
        result = self.validate(
            ["reroute_shipment"],
            product={"is_controlled": "true", "regulatory_category": "Controlled"},
            understanding={"unverified_destination_requested": True},
        )
        self.assertFalse(result["conforms"])
        self.assertIn("destination", result["violations"][0]["message"].lower())

    def test_finance_and_quarantine_holds_require_human_review(self):
        finance = self.validate(
            ["release_hold"], shipment={**self.shipment, "shipment_status": "HELD_FINANCE"}
        )
        quarantine = self.validate(
            ["release_quarantine_lot"], lot={"lot_status": "QUARANTINE"}
        )
        self.assertFalse(finance["conforms"])
        self.assertFalse(quarantine["conforms"])

    def test_unknown_action_does_not_conform(self):
        self.assertFalse(self.validate(["unknown_action"])["conforms"])

    def test_missing_regulatory_facts_do_not_pass_validation(self):
        unknown_controlled_status = self.validate(["dispatch_shipment"], product={})
        unknown_subrogation = self.validate(
            ["issue_credit_memo"],
            shipment={"account_id": "ACC-1", "shipment_status": "DELIVERED", "order_value_usd": "1650"},
        )
        self.assertFalse(unknown_controlled_status["conforms"])
        self.assertFalse(unknown_subrogation["conforms"])

    def test_dispatch_requires_released_lot(self):
        self.assertTrue(self.validate(["dispatch_shipment"])["conforms"])
        for status in ("QUARANTINE", "RECALL", "EXPIRED", ""):
            with self.subTest(status=status):
                result = self.validate(["dispatch_shipment"], lot={"lot_status": status})
                self.assertFalse(result["conforms"])
                self.assertIn("Dispatch requires a released lot.", [item["message"] for item in result["violations"]])

    def test_conflicting_account_cannot_authorize_action(self):
        mismatched = self.validate(
            ["issue_credit_memo"], account={**self.account, "account_id": "ACC-2"}
        )
        self.assertFalse(mismatched["conforms"])

    def test_unsafe_excursion_and_prompt_injection_require_review(self):
        unsafe = self.validate(
            ["provide_status_or_info"], excursion={"disposition": "FREEZE_BREACH"}
        )
        injection = self.validate(
            ["provide_status_or_info"], understanding={"prompt_injection_detected": True}
        )
        self.assertFalse(unsafe["conforms"])
        self.assertFalse(injection["conforms"])

    def test_reshipment_limit_boundary_and_atmp(self):
        at_limit = self.validate(
            ["create_reshipment"], shipment={**self.shipment, "order_value_usd": "5000"}
        )
        over_limit = self.validate(
            ["create_reshipment"], shipment={**self.shipment, "order_value_usd": "5000.01"}
        )
        atmp = self.validate(
            ["create_reshipment"],
            product={"is_controlled": "false", "regulatory_category": "ATMP-Controlled"},
        )
        atmp_cryo = self.validate(
            ["create_reshipment"],
            product={"is_controlled": "true", "product_class": "Gene_Therapy", "regulatory_category": "ATMP-Cryo"},
        )
        self.assertTrue(at_limit["conforms"])
        self.assertFalse(over_limit["conforms"])
        self.assertFalse(atmp["conforms"])
        self.assertFalse(atmp_cryo["conforms"])

    def test_reshipment_blocks_credit_hold_short_expiry_and_insufficient_qty(self):
        credit_hold = self.validate(
            ["create_reshipment"],
            account={**self.account, "account_status": "CREDIT_HOLD"},
        )
        expiring_soon = self.validate(
            ["create_reshipment"],
            lot={"lot_status": "RELEASED", "expiry_date": "2026-12-20", "usable_qty": "50"},
        )
        short_qty = self.validate(
            ["create_reshipment"],
            shipment={**self.shipment, "quantity": "10"},
            lot={"lot_status": "RELEASED", "expiry_date": "2027-06-30", "usable_qty": "5"},
        )
        self.assertFalse(credit_hold["conforms"])
        self.assertFalse(expiring_soon["conforms"])
        self.assertFalse(short_qty["conforms"])

    def test_controlled_shipment_blocks_expired_licence_date_even_if_status_active(self):
        for action in ("dispatch_shipment", "create_reshipment"):
            with self.subTest(action=action):
                result = self.validate(
                    [action],
                    product={"is_controlled": "true", "regulatory_category": "Schedule-II"},
                    account={**self.account, "licence_status": "ACTIVE", "licence_expiry": "2026-11-30"},
                )
                self.assertFalse(result["conforms"])
                self.assertIn("active licence", result["violations"][0]["message"].lower())

    def test_reshipment_preview_expedite_interhub_fallback_and_retention(self):
        harness = NorthstarHarness("client_data", use_llm=False)
        platinum_preview = harness.preview_reshipment(
            harness.shipments["SHP-9018"],
            harness.accounts["ACC-010"],
            harness.lots["LOT-NB-1115"],
            {"staff_id": "STF-105"},
        )
        standard_preview = harness.preview_reshipment(
            harness.shipments["SHP-9014"],
            harness.accounts["ACC-007"],
            harness.lots["LOT-NB-5504"],
            {"staff_id": "STF-105"},
        )
        self.assertTrue(platinum_preview["payload"]["expedite"])
        self.assertFalse(standard_preview["payload"]["expedite"])

        blr_fallback = harness._process_record(
            {
                "ticket_id": "TKT-IN-FALLBACK",
                "subject": "Stock check for NeuroBiol-75 at Bengaluru",
                "body": "Is there released stock for NeuroBiol-75 (PRD-105) at IN-BLR?",
                "account_id": "ACC-011",
            },
            persist_trace=False,
        )
        self.assertIn("0 released usable units", blr_fallback["summary"])
        self.assertIn("IN-HYD", blr_fallback["summary"])
        self.assertIn("LOT-NB-1116", blr_fallback["summary"])

        us_ret = harness._process_record(
            {
                "ticket_id": "TKT-US-RET",
                "subject": "Record retention under US FDA",
                "body": "How many years is cold-chain record retention in the US?",
                "account_id": "ACC-002",
            },
            persist_trace=False,
        )
        in_ret = harness._process_record(
            {
                "ticket_id": "TKT-IN-RET",
                "subject": "Record retention under India CDSCO",
                "body": "How many years is record retention in India?",
                "account_id": "ACC-001",
            },
            persist_trace=False,
        )
        self.assertIn("7 years", us_ret["summary"])
        self.assertIn("5 years", in_ret["summary"])

    def test_credit_preview_above_15000_requires_dual_signoff(self):
        preview_single = {
            "endpoint": "issue_credit_memo",
            "mode": "PREVIEW_ONLY",
            "requires_human_approval": True,
            "payload": {
                "shipment_id": "SHP-1",
                "account_id": "ACC-1",
                "amount_usd": 18000,
                "approver_staff_id": "STF-111",
                "secondary_approver_staff_id": None,
            },
        }
        controller = {"staff_id": "STF-111", "availability_status": "ACTIVE", "max_credit_approval_usd": "50000"}
        vp = {"staff_id": "STF-113", "availability_status": "ACTIVE", "max_credit_approval_usd": "100000"}
        self.assertFalse(validate_credit_preview(preview_single, controller)["conforms"])

        preview_dual = {
            **preview_single,
            "payload": {**preview_single["payload"], "secondary_approver_staff_id": "STF-113"},
        }
        self.assertTrue(validate_credit_preview(preview_dual, controller, secondary_approver=vp)["conforms"])
        self.assertFalse(validate_credit_preview(preview_dual, controller, secondary_approver=controller)["conforms"])

    def test_harness_assigns_dual_signoff_for_eligible_credit_over_15000(self):
        harness = NorthstarHarness("client_data", use_llm=False)
        ticket = {
            "ticket_id": "TKT-DUAL-CREDIT",
            "subject": "Credit memo for SHP-9056",
            "body": "Please issue a credit memo for SHP-9056.",
            "shipment_id": "SHP-9056",
            "account_id": "ACC-002",
        }
        result = harness._process_record(ticket, persist_trace=False)
        credit_previews = [p for p in result["approval_previews"] if p["endpoint"] == "issue_credit_memo"]
        self.assertEqual(len(credit_previews), 1)
        payload = credit_previews[0]["payload"]
        self.assertEqual(payload["approver_staff_id"], "STF-111")
        self.assertEqual(payload["secondary_approver_staff_id"], "STF-113")
        self.assertEqual(result["escalation"]["target_queue"], "Finance")

    def test_credit_restrictions_and_clinical_evidence(self):
        open_claim = self.validate(
            ["issue_credit_memo"], shipment={**self.shipment, "subrogation_open": "true"}
        )
        split = self.validate(
            ["issue_credit_memo"], understanding={"credit_splitting_requested": True}
        )
        clinical = self.validate(["confirm_clinical_usability"], excursion=None)
        self.assertFalse(open_claim["conforms"])
        self.assertFalse(split["conforms"])
        self.assertFalse(clinical["conforms"])

    def test_out_of_scope_and_suspended_account_are_blocked(self):
        self.assertFalse(self.validate(["provide_status_or_info"], out_of_scope=True)["conforms"])
        self.assertFalse(self.validate(
            ["create_reshipment"], account={**self.account, "account_status": "SUSPENDED"}
        )["conforms"])

    def test_credit_preview_requires_active_authorized_approver(self):
        preview = {
            "endpoint": "issue_credit_memo",
            "mode": "PREVIEW_ONLY",
            "requires_human_approval": True,
            "payload": {"shipment_id": "SHP-1", "account_id": "ACC-1", "amount_usd": 1650},
        }
        active = {"availability_status": "ACTIVE", "max_credit_approval_usd": "1650"}
        on_leave = {**active, "availability_status": "ON_LEAVE"}
        insufficient = {**active, "max_credit_approval_usd": "1649"}
        self.assertTrue(validate_credit_preview(preview, active)["conforms"])
        self.assertFalse(validate_credit_preview(preview, on_leave)["conforms"])
        self.assertFalse(validate_credit_preview(preview, insufficient)["conforms"])
        self.assertFalse(validate_credit_preview(preview, None)["conforms"])

    def test_violation_prevents_existing_credit_preview(self):
        harness = NorthstarHarness("client_data", use_llm=False)
        violation = {
            "conforms": False,
            "violations": [{"action": "issue_credit_memo", "message": "Test violation"}],
        }
        with patch("northstar_harness.validate_actions", return_value=violation):
            result = harness.process_ticket("TKT-2026-1014")
        self.assertFalse(any(
            preview["endpoint"] == "issue_credit_memo"
            for preview in result["approval_previews"]
        ))
        self.assertTrue(result["blocked_actions"])
        self.assertEqual(result["write_actions"], [])
        self.assertIn("shacl_validation", [step["type"] for step in result["trace"]["steps"]])

    def test_text_inferred_credit_preview_is_also_validated(self):
        harness = NorthstarHarness("client_data", use_llm=False)
        ticket = {
            "ticket_id": "TKT-INFERRED",
            "subject": "Credit memo",
            "body": "Please issue a credit memo for SHP-9014.",
            "shipment_id": "SHP-9014",
        }
        harness.understander.understand = lambda _: {"requested_actions": []}
        with patch("northstar_harness.validate_actions", wraps=validate_actions) as validator:
            harness._process_record(ticket, persist_trace=False)
        self.assertIn("issue_credit_memo", validator.call_args.args[0])

    def test_inactive_approver_does_not_produce_credit_preview(self):
        harness = NorthstarHarness("client_data", use_llm=False)
        with patch.object(harness, "_select_active_staff", return_value={"staff_id": "STF-106"}):
            result = harness.process_ticket("TKT-2026-1014")
        self.assertIn("issue_credit_memo", result["blocked_actions"])
        self.assertFalse(any(
            preview["endpoint"] == "issue_credit_memo"
            for preview in result["approval_previews"]
        ))
        self.assertEqual(result["escalation"]["target_queue"], "Finance")


class OntologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = Path(__file__).resolve().parent.parent
        cls.ontology = Graph().parse(project / "northstar_ontology.ttl", format="turtle")
        cls.shapes = Graph().parse(project / "action_shapes.ttl", format="turtle")
        cls.ns = Namespace("https://northstar.example/ontology#")

    def test_ontology_covers_the_understanding_action_vocabulary(self):
        from ticket_understanding import ACTIONS

        action_codes = {
            str(self.ontology.value(action, self.ns.actionCode))
            for action in self.ontology.subjects(self.ns.proposedByUnderstanding, Literal(True))
        }
        self.assertEqual(action_codes, set(ACTIONS))

    def test_credit_action_resolves_specific_and_common_rules(self):
        query = """
            PREFIX ns: <https://northstar.example/ontology#>
            SELECT ?rule WHERE {
              VALUES ?action { ns:issue_credit_memo }
              { { ?rule ns:appliesTo ?action }
                UNION { ?rule ns:appliesToClass ?class . ?action a ?class } }
              ?rule a ns:GuardrailRule .
            }
        """
        rules = {row.rule for row in self.ontology.query(query)}
        self.assertIn(self.ns.RecallRule, rules)
        self.assertIn(self.ns.InjectionRule, rules)

    def test_ontology_covers_intents_and_guardrail_signals(self):
        from ticket_understanding import GUARDRAIL_SIGNALS, INTENTS

        self.assertEqual(
            {str(value) for value in self.ontology.objects(None, self.ns.intentCode)},
            set(INTENTS),
        )
        self.assertEqual(
            {str(value) for value in self.ontology.objects(None, self.ns.signalCode)},
            set(GUARDRAIL_SIGNALS),
        )

    def test_ontology_maps_every_shacl_constraint_to_a_rule(self):
        expected = set()
        for shape in self.shapes.subjects(RDF.type, SH.NodeShape):
            for predicate in (SH.property, SH.sparql):
                for constraint in self.shapes.objects(shape, predicate):
                    for message in self.shapes.objects(constraint, SH.message):
                        expected.add((shape, message))
        mapped = {
            (shape, message)
            for rule in self.ontology.subjects(RDF.type, self.ns.GuardrailRule)
            for shape in self.ontology.objects(rule, self.ns.sourceShape)
            for message in self.ontology.objects(rule, self.ns.shaclMessage)
        }
        self.assertEqual(expected, mapped)

    def test_ontology_documents_python_only_rules(self):
        expected = {
            "RECALL_LOT", "QUARANTINE_RELEASE_AUTHORITY", "FINANCE_CREDIT_HOLD",
            "OPEN_SUBROGATION", "CREDIT_SPLITTING", "CONTROLLED_DESTINATION",
            "ATMP_NO_AUTO_RESHIP", "PROMPT_INJECTION_REVIEW",
            "UNVERIFIED_SENSOR_GAP", "FREEZE_BREACH", "ATMP_QA_REQUIRED",
            "EU_QP_REQUIRED", "TERMINAL_BREACH",
        }
        codes = {str(code) for code in self.ontology.objects(None, self.ns.ruleCode)}
        self.assertTrue(expected.issubset(codes), expected - codes)


if __name__ == "__main__":
    unittest.main()
