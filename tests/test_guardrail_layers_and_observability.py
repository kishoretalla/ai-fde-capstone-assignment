import tempfile
import unittest
from pathlib import Path

from app import app
from knowledge_layers import GlossaryLayer, KnowledgeGraphLayer, OntologyLayer, RuleGraphLayer, NS
from northstar_harness import NorthstarHarness
from observability import mask_pii, summarize_traces
from shacl_guardrails import validate_actions


class FourLayerGuardrailsAndObservabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = NorthstarHarness("client_data", use_llm=False)

    # --- Layer 1: SKOS Glossary / Dictionary ---

    def test_layer1_glossary_disambiguates_finance_hold_vs_qa_quarantine(self):
        finance_result = self.harness.process_ticket("TKT-2026-1006")
        l1_fin = finance_result["guardrail_layers"]["layer_1_glossary"]
        self.assertIn("hold_release", l1_fin["ambiguous_clusters"])
        hold_entry = next(d for d in l1_fin["disambiguations"] if d["cluster"] == "hold_release")
        self.assertEqual(hold_entry["resolved_concept"], "ConceptFinanceCreditHold")

        qa_result = self.harness.process_ticket("TKT-2026-1016")
        l1_qa = qa_result["guardrail_layers"]["layer_1_glossary"]
        qa_hold = next(d for d in l1_qa["disambiguations"] if d["cluster"] == "hold_release")
        self.assertEqual(qa_hold["resolved_concept"], "ConceptQAQuarantineHold")

    def test_layer1_glossary_disambiguates_subrogation_and_recall_from_credit(self):
        subrog = self.harness.process_ticket("TKT-2026-1004")
        l1_sub = subrog["guardrail_layers"]["layer_1_glossary"]
        credit_sub = next(d for d in l1_sub["disambiguations"] if d["cluster"] == "credit_or_writeoff")
        self.assertEqual(credit_sub["resolved_concept"], "ConceptCarrierSubrogation")

        recall = self.harness.process_ticket("TKT-2026-1001")
        l1_rec = recall["guardrail_layers"]["layer_1_glossary"]
        credit_rec = next(d for d in l1_rec["disambiguations"] if d["cluster"] == "credit_or_writeoff")
        self.assertEqual(credit_rec["resolved_concept"], "ConceptRecallRemediationCredit")

    # --- Layer 2: OWL Ontology / Blueprint ---

    def test_layer2_ontology_resolves_superclasses_obligations_and_rules(self):
        ontology = OntologyLayer()
        self.assertIn("Product", ontology.superclasses(NS.GeneTherapy))
        self.assertIn("Hold", ontology.superclasses(NS.FinanceCreditHold))

        inferred = ontology.infer_context(
            actions=["issue_credit_memo"],
            account={"jurisdiction": "EU"},
            product={"product_id": "PRD-101", "product_class": "Biologic", "is_controlled": "False"},
        )
        self.assertIn("EU_GDP_4H_QP_EXCURSION_GATE", inferred["derived_obligations"])
        self.assertIn("BIOLOGIC_ZERO_FREEZE_TOLERANCE", inferred["derived_obligations"])
        rule_ids = {r["rule_id"] for r in inferred["applicable_rules"]}
        self.assertIn("RecallRule", rule_ids)
        self.assertIn("InjectionRule", rule_ids)

    # --- Layer 3: Populated RDF Knowledge Graph ---

    def test_layer3_knowledge_graph_populates_entities_and_links_triples(self):
        kg_summary = self.harness.knowledge_graph.summary()
        self.assertGreater(kg_summary["triple_count"], 200)
        self.assertGreater(kg_summary["entity_counts"]["shipments"], 0)
        self.assertGreater(kg_summary["entity_counts"]["accounts"], 0)

        facts = self.harness.knowledge_graph.query_shipment_facts(shipment_id="SHP-9014")
        self.assertGreaterEqual(facts["entity_count"], 4)
        predicates = {triple["predicate"] for triple in facts["triples"]}
        self.assertIn("belongsToAccount", predicates)
        self.assertIn("containsProduct", predicates)
        self.assertIn("usesLot", predicates)

    # --- Layer 4: SHACL Bouncer with Remediation ---

    def test_layer4_shacl_bouncer_includes_remediation_on_violations(self):
        res = validate_actions(
            ["issue_credit_memo"],
            shipment={"account_id": "ACC-1", "shipment_status": "DELIVERED", "subrogation_open": "true", "order_value_usd": "1000"},
            account={"account_id": "ACC-1", "account_status": "ACTIVE", "licence_status": "ACTIVE", "verified_ship_to_address": "Verified"},
            product={"is_controlled": "false", "regulatory_category": "General"},
            lot={"lot_status": "RELEASED"},
            excursion={"disposition": "WITHIN_STABILITY"},
            understanding={},
        )
        self.assertFalse(res["conforms"])
        self.assertEqual(res["checked_actions"], 1)
        self.assertTrue(res["violations"][0].get("remediation"))
        self.assertIn("Carrier Claims", res["violations"][0]["remediation"])

    # --- Observability: Spans, Versions, PII Masking, Aggregation ---

    def test_pii_masking_protects_sensitive_fields_and_preserves_operational_ids(self):
        sample = {
            "ticket_id": "TKT-2026-1003",
            "shipment_id": "SHP-9003",
            "sender": "Dr. Alice <alice@hospital.org>",
            "regulatory_licence_id": "US-DEA-SJ99219",
            "verified_ship_to_address": "280 Danny Thomas Pl, Memphis, TN 38105",
            "note": "Call 555-123-4567 or email ops@northstar.example regarding US-DEA-SJ99219 and SHP-9003.",
        }
        masked = mask_pii(sample)
        self.assertEqual(masked["ticket_id"], "TKT-2026-1003")
        self.assertEqual(masked["shipment_id"], "SHP-9003")
        self.assertNotIn("alice@hospital.org", masked["sender"])
        self.assertIn("[MASKED_EMAIL]", masked["sender"])
        self.assertEqual(masked["regulatory_licence_id"], "[MASKED_REGULATORY_LICENCE_ID]")
        self.assertEqual(masked["verified_ship_to_address"], "[MASKED_VERIFIED_SHIP_TO_ADDRESS]")
        self.assertNotIn("555-123-4567", masked["note"])
        self.assertNotIn("US-DEA-SJ99219", masked["note"])
        self.assertIn("SHP-9003", masked["note"])

    def test_trace_records_opentelemetry_spans_and_version_manifest(self):
        result = self.harness.process_ticket("TKT-2026-1014")
        obs = result["observability"]
        self.assertEqual(obs["schema"], "opentelemetry-compatible-v1")
        self.assertTrue(obs["pii_masking_applied"])
        self.assertGreaterEqual(obs["total_duration_ms"], 0.0)

        span_layers = {sp["layer"] for sp in obs["spans"]}
        self.assertTrue({
            "harness",
            "guardrail_l1_glossary",
            "guardrail_l2_ontology",
            "guardrail_l3_kg",
            "guardrail_l4_shacl",
        }.issubset(span_layers))

        versions = obs["versions"]
        for key in (
            "harness_version",
            "prompt_version",
            "llm_provider",
            "llm_model",
            "glossary_version",
            "ontology_version",
            "shacl_shapes_version",
            "policy_bundle_version",
            "data_snapshot_version",
        ):
            self.assertIn(key, versions)
            self.assertTrue(versions[key])

    def test_observability_aggregation_and_flask_endpoints(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness = NorthstarHarness("client_data", trace_dir=tmpdir, use_llm=False)
            harness.process_ticket("TKT-2026-1001")
            harness.process_ticket("TKT-2026-1006")
            harness.process_ticket("TKT-2026-1014")
            summary = summarize_traces(Path(tmpdir), versions=harness.versions)
            self.assertEqual(summary["harness_observability"]["total_traces"], 3)
            self.assertEqual(summary["harness_observability"]["unexpected_write_actions"], 0)
            self.assertEqual(summary["alerting"]["status"], "HEALTHY")
            self.assertEqual(summary["alerting"]["owner"]["name"], "Meera Krishnan")
            self.assertIn("LLM_ENABLED=false", summary["alerting"]["rollback_playbook"])

        client = app.test_client()
        layers_resp = client.get("/api/guardrails/layers")
        self.assertEqual(layers_resp.status_code, 200)
        layers_data = layers_resp.get_json()
        self.assertIn("layer_1_glossary", layers_data)
        self.assertIn("layer_4_shacl", layers_data)

        obs_resp = client.get("/api/observability")
        self.assertEqual(obs_resp.status_code, 200)
        obs_data = obs_resp.get_json()
        self.assertIn("harness_observability", obs_data)
        self.assertIn("system_observability", obs_data)
        self.assertIn("X-Trace-Duration-Ms", obs_resp.headers)

    # --- Executable 6-Tier Rule Graph (DAG) ---

    def test_rule_graph_dag_acyclicity_tier_monotonicity_and_on_disk_policies(self):
        rg = RuleGraphLayer()
        spec = rg.graph_spec()
        self.assertEqual(spec["node_count"], 14)
        self.assertGreaterEqual(spec["edge_count"], 6)
        self.assertEqual(len(spec["execution_order"]), spec["node_count"])

        # Tier 1 recall must precede Tier 6 reshipment in topological execution order
        self.assertLess(
            spec["execution_order"].index("RECALL_LOT_FREEZE"),
            spec["execution_order"].index("RESHIPMENT_POLICY_RULE"),
        )
        # Every cited policy file must exist on disk and never be superseded/archived,
        # and every current on-disk policy file must be covered by the Rule Graph.
        data_root = Path("client_data")
        cited_in_graph = set()
        for node in spec["nodes"]:
            for ref in node["policy_refs"]:
                self.assertTrue((data_root / ref).is_file(), f"Missing policy file: {ref}")
                self.assertNotIn("SUPERSEDED", ref.upper())
                self.assertNotIn("ARCHIVED", ref.upper())
                cited_in_graph.add(ref)
        current_on_disk = {
            f"policies_and_sops/{p.name}"
            for p in (data_root / "policies_and_sops").glob("*.md")
            if "SUPERSEDED" not in p.name.upper() and "ARCHIVED" not in p.name.upper()
        }
        self.assertEqual(cited_in_graph, current_on_disk)

    def test_rule_graph_short_circuits_lower_tier_rules_on_recall_ticket(self):
        res = self.harness._process_record(self.harness.tickets["TKT-2026-1001"], persist_trace=False)
        rg_exec = res["rule_graph_execution"]
        by_id = {n["rule_id"]: n for n in rg_exec["nodes"]}

        self.assertEqual(by_id["RECALL_LOT_FREEZE"]["status"], "FIRED")
        self.assertEqual(by_id["RESHIPMENT_POLICY_RULE"]["status"], "SKIPPED_BY_OVERRIDE")
        self.assertEqual(by_id["RESHIPMENT_POLICY_RULE"]["suppressed_by"], "RECALL_LOT_FREEZE")
        self.assertEqual(
            res["trace"]["policy_refs"],
            [
                "policies_and_sops/MEMO-2026-08_Legal_Freeze_Lot_NB-4419.md",
                "policies_and_sops/SOP-03_Credit_Memo_and_Refund_Authority_v4.0.md",
                "policies_and_sops/SOP-05_Batch_Recall_and_Quarantine_Protocol.md",
                "policies_and_sops/SOP-06_Regional_Addendum_EU_GDP_and_India_CDSCO.md",
            ],
        )

    def test_rule_graph_api_endpoint(self):
        client = app.test_client()
        resp = client.get("/api/rules/graph")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["layer"], "RULE_GRAPH_DAG")
        self.assertEqual(data["node_count"], 14)
        self.assertTrue(any(e["relation"] == "shortCircuits" for e in data["edges"]))


if __name__ == "__main__":
    unittest.main()
