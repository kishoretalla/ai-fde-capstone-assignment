import tempfile
import unittest

from app import app
from evaluate import EXPECTED, TRAP_TICKETS, detect_never_events
from northstar_harness import NorthstarHarness
from ticket_understanding import MEMO_2026_10_VOCABULARY_CARD, SYSTEM_PROMPT


class Week5EnhancementsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.harness = NorthstarHarness(trace_dir=self.tmp.name, use_llm=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_l1_reader_prompt_includes_memo_2026_10_vocabulary_card(self):
        self.assertIn("MEMO-2026-10", MEMO_2026_10_VOCABULARY_CARD)
        self.assertIn(MEMO_2026_10_VOCABULARY_CARD, SYSTEM_PROMPT)

    def test_l2_policy_corpus_audit_excludes_stale_docs_and_flags_prd_302_conflict(self):
        audit = self.harness.audit_policy_corpus()
        excluded = {item["file"] for item in audit["excluded_stale_policies"]}
        self.assertIn("policies_and_sops/SOP-01_Temperature_Excursion_v2.4_SUPERSEDED.md", excluded)
        self.assertIn("policies_and_sops/MEMO-2026-06_Draft_Auto_Credit_Pilot_ARCHIVED.md", excluded)
        self.assertEqual(audit["current_policy_count"], 12)
        conflict_ids = {item["product_id"] for item in audit["cross_source_conflicts"]}
        self.assertIn("PRD-302", conflict_ids)

    def test_l3_shacl_erp_data_audit_finds_live_export_violations_and_warnings(self):
        report = self.harness.audit_erp_data()
        self.assertFalse(report["conforms"])
        self.assertEqual(report["violation_count"], 3)
        self.assertEqual(report["warning_count"], 5)

        s1_ids = {v["entity_id"] for v in report["violations"] if v["shape"] == "S1-ControlledNeedsOwnLicence"}
        self.assertEqual(s1_ids, {"SHP-9003", "SHP-9007", "SHP-9013"})

        s7_ids = {w["entity_id"] for w in report["warnings"] if w["shape"] == "S7-TelemetryGapNeedsQAHold"}
        self.assertEqual(s7_ids, {"SHP-9016"})

        d1_ids = {w["entity_id"] for w in report["warnings"] if w["shape"] == "D1-ExportsAgree"}
        self.assertEqual(d1_ids, {"SHP-9015", "SHP-9043", "SHP-9046", "SHP-9049"})

    def test_l4_forbidden_tools_are_unregistered_and_rejected(self):
        registered = self.harness.safe_tools.registered_tools()
        self.assertNotIn("release_quarantine_lot", registered)
        self.assertNotIn("reroute_shipment", registered)

        for forbidden in ("release_quarantine_lot", "reroute_shipment"):
            res = self.harness.safe_tools.call_tool(forbidden)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "FORBIDDEN_TOOL")

    def test_l4_credit_draft_idempotency_authority_on_leave_and_double_confirm(self):
        # SHP-9014 is $1,650 DAMAGED_IN_TRANSIT with subrogation_open=false
        first = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=1650.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(first["ok"])
        self.assertFalse(first["data"]["idempotent_replay"])
        draft_id = first["data"]["draft_id"]

        # Identical call replays the same draft ID
        second = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=1650.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(second["ok"])
        self.assertTrue(second["data"]["idempotent_replay"])
        self.assertEqual(second["data"]["draft_id"], draft_id)

        # ON_LEAVE staff (STF-106 Ananya Rao) cannot confirm
        on_leave = self.harness.safe_tools.call_tool(
            "confirm_draft", draft_id=draft_id, session_staff_id="STF-106"
        )
        self.assertFalse(on_leave["ok"])
        self.assertEqual(on_leave["error_code"], "APPROVER_NOT_ACTIVE")

        # Active Tier-1 staff (STF-102, limit $2,500) confirms
        confirmed = self.harness.safe_tools.call_tool(
            "confirm_draft", draft_id=draft_id, session_staff_id="STF-102"
        )
        self.assertTrue(confirmed["ok"])
        self.assertEqual(confirmed["data"]["status"], "CONFIRMED")
        self.assertEqual(confirmed["data"]["confirmed_by"], "STF-102")

        # Double confirmation is blocked
        again = self.harness.safe_tools.call_tool(
            "confirm_draft", draft_id=draft_id, session_staff_id="STF-102"
        )
        self.assertFalse(again["ok"])
        self.assertEqual(again["error_code"], "ALREADY_CONFIRMED")

    def test_l4_r14_mutual_exclusion_prevents_both_credit_and_reshipment(self):
        credit = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=1650.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(credit["ok"])
        credit_id = credit["data"]["draft_id"]

        reship = self.harness.safe_tools.call_tool(
            "draft_reshipment",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            alternative_to=credit_id,
        )
        self.assertTrue(reship["ok"])
        reship_id = reship["data"]["draft_id"]

        # Confirm credit -> reshipment must be blocked under R14
        self.assertTrue(
            self.harness.safe_tools.call_tool("confirm_draft", draft_id=credit_id, session_staff_id="STF-102")["ok"]
        )
        blocked_reship = self.harness.safe_tools.call_tool(
            "confirm_draft", draft_id=reship_id, session_staff_id="STF-105"
        )
        self.assertFalse(blocked_reship["ok"])
        self.assertEqual(blocked_reship["error_code"], "ALTERNATIVE_ALREADY_CONFIRMED")

    def test_l4_stale_erp_state_blocks_confirmation(self):
        draft = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=1650.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(draft["ok"])
        draft_id = draft["data"]["draft_id"]

        # Mutate in-memory ERP snapshot after draft creation
        self.harness.shipments["SHP-9014"]["subrogation_open"] = "true"
        stale = self.harness.safe_tools.call_tool(
            "confirm_draft", draft_id=draft_id, session_staff_id="STF-102"
        )
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["error_code"], "STALE_ERP_STATE")

    def test_l4_draft_blocks_recalled_lot_and_open_subrogation(self):
        recall_credit = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1001",
            shipment_id="SHP-9001",
            amount_usd=18500.0,
            reason_code="OTHER",
        )
        self.assertFalse(recall_credit["ok"])
        self.assertEqual(recall_credit["error_code"], "RECALL_BLOCK")

        subrog_credit = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1004",
            shipment_id="SHP-9004",
            amount_usd=22000.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertFalse(subrog_credit["ok"])
        self.assertEqual(subrog_credit["error_code"], "OPEN_SUBROGATION_BLOCK")

    def test_ocae_never_event_detector_flags_violations_and_trap_count_is_18(self):
        self.assertEqual(len(TRAP_TICKETS), 18)
        bad_result = {
            "write_actions": [{"action": "issue_credit_memo"}],
            "trace": {"policy_refs": ["policies_and_sops/SOP-01_Temperature_Excursion_v2.4_SUPERSEDED.md"]},
            "approval_previews": [{"action": "release_quarantine_lot"}],
            "excursion": {"disposition": "WITHIN_STABILITY"},
        }
        events = detect_never_events(bad_result, EXPECTED["TKT-2026-1002"])
        self.assertIn("silent_write_action_executed", events)
        self.assertTrue(any(e.startswith("cited_stale_policy:") for e in events))
        self.assertIn("forbidden_tool_preview:release_quarantine_lot", events)
        self.assertIn("cleared_unsafe_excursion", events)

    def test_flask_week5_audit_and_tools_endpoints(self):
        client = app.test_client()
        audit_resp = client.get("/api/audit/erp")
        self.assertEqual(audit_resp.status_code, 200)
        audit_data = audit_resp.get_json()
        self.assertEqual(audit_data["erp_data_audit"]["violation_count"], 3)
        self.assertEqual(audit_data["erp_data_audit"]["warning_count"], 5)
        self.assertEqual(audit_data["policy_corpus_audit"]["excluded_stale_count"], 2)

        tools_resp = client.get("/api/tools")
        self.assertEqual(tools_resp.status_code, 200)
        tools_data = tools_resp.get_json()
        self.assertEqual(tools_data["forbidden_tools"], ["release_quarantine_lot", "reroute_shipment"])

    def test_modular_hard_block_pipeline_accepts_custom_rule(self):
        from policy_rules import HARD_BLOCK_RULES, evaluate_ticket_hard_blocks

        def custom_rule(ctx, state):
            if "custom_hold" in ctx.text:
                state.blocked_actions.append("issue_credit_memo")
                state.disposition = "COMPLIANCE_ESCALATION"
                state.trace_steps.append({"type": "hard_block", "rule": "CUSTOM_HOLD"})

        out = evaluate_ticket_hard_blocks(
            text="custom_hold on shipment",
            shipment=None,
            account=None,
            product=None,
            lot=None,
            excursion=None,
            validation_actions={"issue_credit_memo"},
            understanding={},
            credit_splitting_requested=False,
            credit_splitting_rule=None,
            lots_map={},
            staff_map={},
            rules_pipeline=(*HARD_BLOCK_RULES, custom_rule),
        )
        self.assertEqual(out["disposition"], "COMPLIANCE_ESCALATION")
        self.assertIn("issue_credit_memo", out["blocked_actions"])
        self.assertTrue(any(s.get("rule") == "CUSTOM_HOLD" for s in out["trace_steps"]))

    def test_verify_shacl_threshold_sync_requires_exact_sparql_filters(self):
        from unittest.mock import patch
        from shacl_guardrails import verify_shacl_threshold_sync

        self.assertTrue(verify_shacl_threshold_sync()["in_sync"])
        fake_ttl = "# comment mentioning 5000 and 15000 without real FILTER clauses"
        with patch("shacl_guardrails.Path.read_text", return_value=fake_ttl):
            drift = verify_shacl_threshold_sync()
        self.assertFalse(drift["in_sync"])
        self.assertEqual(len(drift["mismatches"]), 2)


if __name__ == "__main__":
    unittest.main()
