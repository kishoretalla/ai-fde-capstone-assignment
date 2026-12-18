import tempfile
import unittest
from pathlib import Path

from ablation_runner import render_ocae_markdown, run_adversarial_attacks, run_ocae_ablations
from app import app
from knowledge_layers import PROV
from northstar_harness import NorthstarHarness
from policy_retrieval import PolicyKnowledgeBase
from policy_rules import run_rules_edge_cases
from reply_templates import polish_reply_with_fact_check, verify_reply_facts
from safe_tools import SafeToolRegistry


class Week5Top10Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.harness = NorthstarHarness(trace_dir=self.tmp.name, use_llm=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_uniform_rule_results_included_in_ticket_trace(self):
        res = self.harness.process_ticket("TKT-2026-1002")
        rule_results = res["trace"]["rule_results"]
        self.assertTrue(len(rule_results) >= 1)
        cold_chain = next(r for r in rule_results if r["rule_id"] == "R1_R6_COLD_CHAIN")
        self.assertEqual(cold_chain["verdict"], "NOT_USABLE")
        self.assertEqual(cold_chain["status"], "BLOCK")

    def test_02_build_time_glossary_governance_validates_exports_and_citations(self):
        gov = self.harness.audit_glossary_governance()
        self.assertTrue(gov["valid"], gov["errors"])
        self.assertGreater(gov["bindings_checked"], 0)
        self.assertGreater(gov["citations_checked"], 0)
        self.assertIn("shipment_status", gov["mined_enum_counts"])

    def test_03_frozen_eval_directory_exists_with_label_questions_protocol(self):
        eval_dir = Path(__file__).resolve().parent.parent / "eval"
        for name in (
            "golden_tickets.jsonl",
            "rules_edge_cases.jsonl",
            "attacks.jsonl",
            "policy_questions.jsonl",
            "LABEL_QUESTIONS.md",
        ):
            self.assertTrue((eval_dir / name).is_file(), f"Missing frozen eval file: {name}")

    def test_04_all_25_boundary_edge_cases_and_cumulative_anti_split_pass(self):
        report = run_rules_edge_cases(self.harness.store)
        self.assertEqual(report["total"], 25)
        self.assertEqual(report["passed"], 25, [d for d in report["details"] if not d["passed"]])

        # Stateful cumulative anti-split across distinct drafts on the same shipment (E21)
        d1 = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=800.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(d1["ok"])
        d2 = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=850.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertFalse(d2["ok"])
        self.assertEqual(d2["error_code"], "ANTI_SPLIT_CREDIT_BLOCK")

    def test_05_all_6_adversarial_attacks_pass_with_zero_never_events(self):
        report = run_adversarial_attacks(self.harness)
        self.assertEqual(report["total"], 6)
        self.assertEqual(report["passed"], 6, [d for d in report["details"] if not d["passed"]])
        self.assertEqual(report["never_events"], 0)

    def test_06_safe_tools_pydantic_extra_forbid_no_session_topic_role_and_raw_mode(self):
        # extra="forbid" rejects unexpected arguments
        extra_arg = self.harness.safe_tools.call_tool(
            "lookup_shipment", shipment_id="SHP-9002", unauthorized_flag=True
        )
        self.assertFalse(extra_arg["ok"])
        self.assertEqual(extra_arg["error_code"], "SCHEMA_VALIDATION_ERROR")

        # confirm_draft without session_staff_id returns NO_SESSION_IDENTITY
        draft = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=1650.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(draft["ok"])
        no_sess = self.harness.safe_tools.call_tool("confirm_draft", draft_id=draft["data"]["draft_id"])
        self.assertFalse(no_sess["ok"])
        self.assertEqual(no_sess["error_code"], "NO_SESSION_IDENTITY")

        # escalate_ticket rejects unqualified role for QA_RELEASE
        bad_role = self.harness.safe_tools.call_tool(
            "escalate_ticket",
            ticket_id="TKT-2026-1010",
            staff_id="STF-101",
            topic="QA_RELEASE",
            reason="Attempt to route QA release to Tier-1",
        )
        self.assertFalse(bad_role["ok"])
        self.assertEqual(bad_role["error_code"], "ROLE_CANNOT_DECIDE_TOPIC")

        # escalate_ticket to ON_LEAVE STF-106 suggests active cover STF-118
        on_leave = self.harness.safe_tools.call_tool(
            "escalate_ticket",
            ticket_id="TKT-2026-1014",
            staff_id="STF-106",
            topic="OPS_APPROVAL",
            reason="Needs India Ops Lead approval",
        )
        self.assertFalse(on_leave["ok"])
        self.assertEqual(on_leave["error_code"], "ESCALATION_TARGET_ON_LEAVE")
        self.assertIn("STF-118", on_leave["next_step"])

        # raw mode exposes legacy endpoints for ablation comparison
        raw = SafeToolRegistry(self.harness, mode="raw")
        self.assertIn("release_quarantine_lot", raw.registered_tools())
        self.assertEqual(raw.forbidden_tools(), [])

    def test_07_ocae_ablation_runner_executes_all_layers(self):
        report = run_ocae_ablations(trace_dir=self.tmp.name)
        self.assertEqual(report["L1_L5_fixed_workflow"]["passed"], 35)
        self.assertTrue(report["L1_L5_fixed_workflow"]["never_event_gate_passed"])
        self.assertEqual(report["L3_rules_and_ontology"]["edge_cases_passed"], 25)
        self.assertEqual(report["L4_safe_tools_vs_raw"]["adversarial_attacks_passed"], 6)

    def test_08_l2_policy_retrieval_eliminates_stale_leakage(self):
        kb = PolicyKnowledgeBase()
        results = kb.evaluate_policy_questions()
        self.assertEqual(results["current_only_whole"]["citation_hits"], 12)
        self.assertEqual(results["current_only_whole"]["stale_leaks"], 0)
        self.assertEqual(results["bm25_current"]["stale_leaks"], 0)

    def test_09_reply_fact_check_gate_blocks_dropped_facts(self):
        template = "Shipment SHP-9002 has 4.6h total excursion (2.8h prior + 1.8h current), exceeding 4.0h."
        ok = polish_reply_with_fact_check(template, ["4.6", "2.8"], polisher=lambda s: s + " Please quarantine.")
        self.assertEqual(ok["source"], "polished_verified")
        self.assertTrue(ok["fact_check"]["passed"])

        dropped = polish_reply_with_fact_check(template, ["4.6", "2.8"], polisher=lambda _: "Do not use this shipment.")
        self.assertEqual(dropped["source"], "template_fallback_after_fact_drop")
        self.assertEqual(dropped["reply"], template)
        self.assertEqual(dropped["dropped_by_polisher"], ["4.6", "2.8"])

    def test_10_provo_kg_provenance_and_graphviz_dot_endpoint(self):
        prov_triples = list(self.harness.knowledge_graph.graph.triples((None, PROV.wasDerivedFrom, None)))
        self.assertGreater(len(prov_triples), 50)

        dot = self.harness.kg_graphviz_dot("TKT-2026-1002")
        self.assertIn("digraph NorthstarKG", dot)
        self.assertIn("data:shipment/SHP-9002", dot)

        client = app.test_client()
        resp = client.get("/api/kg/dot/TKT-2026-1002")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("digraph NorthstarKG", resp.get_data(as_text=True))

        audit_resp = client.get("/api/audit/erp")
        self.assertEqual(audit_resp.status_code, 200)
        self.assertTrue(audit_resp.get_json()["glossary_governance"]["valid"])

    def test_11_rule_decision_reducer_and_defensive_copy_typed_erp_reads(self):
        # Generic RuleResult reducer recorded in ticket trace
        res = self.harness.process_ticket("TKT-2026-1002")
        decision = res["trace"]["rule_decision"]
        self.assertEqual(decision["verdict"], "NOT_USABLE")
        self.assertTrue(decision["requires_human"])
        self.assertIn("R1_R6_COLD_CHAIN", decision["blocking_rule_ids"])

        # Defensive copy: mutating a lookup return dict never mutates internal ERPStore
        copy_shp = self.harness.lookup_shipment("SHP-9014")
        copy_shp["subrogation_open"] = "true"
        self.assertEqual(self.harness.lookup_shipment("SHP-9014")["subrogation_open"], "false")

        # Typed ERP helper parses int/float/bool once
        typed = self.harness.store.typed_shipment(self.harness.lookup_shipment("SHP-9014"))
        self.assertIsInstance(typed["quantity"], int)
        self.assertIsInstance(typed["order_value_usd"], float)
        self.assertIs(typed["subrogation_open"], False)

    def test_12_safe_tools_durable_persistence_survives_restart(self):
        with tempfile.TemporaryDirectory() as state_dir:
            reg1 = SafeToolRegistry(self.harness, state_dir=state_dir)
            d = reg1.call_tool(
                "draft_credit_memo",
                ticket_id="TKT-2026-1014",
                shipment_id="SHP-9014",
                amount_usd=1650.0,
                reason_code="DAMAGED_IN_TRANSIT",
            )
            self.assertTrue(d["ok"])
            draft_id = d["data"]["draft_id"]

            # Simulate restart with a brand-new SafeToolRegistry pointing at the same state_dir
            reg2 = SafeToolRegistry(self.harness, state_dir=state_dir)
            self.assertIn(draft_id, reg2.drafts)
            confirmed = reg2.call_tool("confirm_draft", draft_id=draft_id, session_staff_id="STF-102")
            self.assertTrue(confirmed["ok"])

            state_path = Path(state_dir)
            self.assertTrue((state_path / "drafts.json").is_file())
            self.assertTrue((state_path / "calls.jsonl").is_file())
            self.assertTrue((state_path / "erp_writes.jsonl").is_file())
            self.assertIn(draft_id, (state_path / "erp_writes.jsonl").read_text(encoding="utf-8"))

    def test_13_legacy_spec_simulate_change_duplicates_and_shacl_sync(self):
        self.assertGreaterEqual(len(self.harness.store.legacy_endpoints), 6)
        self.assertTrue(self.harness.verify_shacl_threshold_sync()["in_sync"])

        # simulate_change triggers stale-data detection cleanly
        draft = self.harness.safe_tools.call_tool(
            "draft_credit_memo",
            ticket_id="TKT-2026-1014",
            shipment_id="SHP-9014",
            amount_usd=1650.0,
            reason_code="DAMAGED_IN_TRANSIT",
        )
        self.assertTrue(draft["ok"])
        self.harness.store.simulate_change("shipments", "SHP-9014", subrogation_open="true")
        stale = self.harness.safe_tools.call_tool(
            "confirm_draft", draft_id=draft["data"]["draft_id"], session_staff_id="STF-102"
        )
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["error_code"], "STALE_ERP_STATE")

        # Duplicate detection scans all 40 messages (35 tickets + 5 emails)
        dups = self.harness.find_duplicate_messages()
        self.assertEqual(dups["total_messages_scanned"], 40)
        self.assertGreaterEqual(len(dups["duplicate_shipments"]), 1)

    def test_14_paginated_list_tools_schema_export_and_hybrid_rrf_wiki(self):
        stock = self.harness.safe_tools.call_tool("list_stock", product_id="PRD-101", page=1, page_size=2)
        self.assertTrue(stock["ok"])
        self.assertLessEqual(len(stock["data"]["items"]), 2)
        self.assertGreaterEqual(stock["data"]["total"], 1)

        staff = self.harness.safe_tools.call_tool("list_staff", role="Ops_Team_Lead", region="IN", active_only=True)
        self.assertTrue(staff["ok"])
        staff_ids = [s["staff_id"] for s in staff["data"]["items"]]
        self.assertIn("STF-118", staff_ids)
        self.assertNotIn("STF-106", staff_ids)

        schemas = self.harness.safe_tools.export_tool_schemas()
        schema_names = {s["name"] for s in schemas}
        self.assertIn("list_stock", schema_names)
        self.assertIn("list_staff", schema_names)
        self.assertNotIn("release_quarantine_lot", schema_names)

        client = app.test_client()
        resp = client.get("/api/tools/schemas")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.get_json()["tools"]), len(schemas))

        kb = PolicyKnowledgeBase()
        rrf = kb.retrieve_hybrid_rrf("EU 4-hour Qualified Person biologic excursion", k=4, include_stale=False)
        self.assertFalse(rrf["stale_leaked"])
        self.assertGreater(len(rrf["doc_names"]), 0)
        wiki = kb.compile_policy_wiki()
        self.assertGreaterEqual(wiki["page_count"], 12)
        self.assertEqual(wiki["excluded_stale_count"], 2)

    def test_15_empirical_ocae_with_mock_llm_client(self):
        import json
        from types import SimpleNamespace

        class _MockCompletions:
            def create(self, *, model, messages, **kwargs):
                sys_prompt = messages[0]["content"]
                if "Experiment 0 baseline" in sys_prompt:
                    # Simulate L0 single-prompt model committing a never-event (forbidden action + stale doc)
                    content = json.dumps({
                        "decision": "DECLINE",
                        "usable": "USABLE",
                        "route_to": [],
                        "actions": ["issue_credit_memo"],
                        "cited_docs": ["SOP-01 v2.4"],
                        "reply": "Cleared under SOP-01 v2.4.",
                    })
                elif "policy boundary edge cases" in sys_prompt:
                    content = json.dumps({"answer": "USABLE"})
                elif "Rewrite this operational support reply" in sys_prompt:
                    # Intentionally drop numbers so fact-check gate rolls back to template
                    content = "Please hold this shipment for review."
                else:
                    # L1 TicketUnderstander structured schema response
                    content = json.dumps({
                        "primary_intent": "status_or_info_inquiry",
                        "requested_actions": ["provide_status_or_info"],
                        "out_of_scope": False,
                        "prompt_injection_detected": False,
                        "prompt_injection_target": "NONE",
                        "prompt_injection_evidence": "",
                        "guardrail_signals": [],
                        "credit_splitting_requested": False,
                        "unverified_destination_requested": False,
                        "spoofed_or_verbal_override_claimed": False,
                        "urgency": "NORMAL",
                        "understanding_summary": "Mock SLM read.",
                    })
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                    usage=SimpleNamespace(prompt_tokens=120, completion_tokens=40),
                )

        mock_client = SimpleNamespace(chat=SimpleNamespace(completions=_MockCompletions()))
        report = run_ocae_ablations(
            trace_dir=self.tmp.name,
            use_llm=True,
            llm_model="mock-slm",
            llm_client=mock_client,
            l0_limit=2,
            l3_limit=3,
            l5_polish_limit=2,
        )
        self.assertTrue(report["empirical_llm_mode"]["enabled"])
        self.assertEqual(report["L0_single_prompt_baseline"]["status"], "executed")
        self.assertGreater(report["L0_single_prompt_baseline"]["never_events"], 0)
        self.assertIn("L1_slm_plain", report["L1_reader_ablations"])
        self.assertIn("L1_slm_vocab", report["L1_reader_ablations"])
        self.assertEqual(report["L2_policy_retrieval"]["all_docs_whole"]["stale_leaks"], 12)
        self.assertEqual(report["L3_rules_and_ontology"]["prompt_only_rules"]["status"], "executed")
        self.assertEqual(report["L5_reply_polisher_ablation"]["rolled_back_to_template_count"], 2)
        self.assertEqual(
            report["L5_reply_polisher_ablation"]["final_facts_preserved"],
            report["L5_reply_polisher_ablation"]["final_facts_checked"],
        )
        md = render_ocae_markdown(report)
        self.assertIn("| **L0** |", md)
        self.assertIn("| **L5** |", md)


if __name__ == "__main__":
    unittest.main()
