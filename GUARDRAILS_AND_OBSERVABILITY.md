# Northstar BioLogistics — 4-Layer Guardrails & Observability Architecture

This document describes the executable **4-Layer Guardrails** and **Observability** design implemented for the Northstar BioLogistics Operations Pilot, following Session 4 (*Guardrails and Observability*).

## 1. Why Prompts Alone Are Not Enough

Hospital and operations tickets mix ambiguous everyday phrases (`"release the hold"`, `"write-off"`, `"warm box"`, `"drop at side building"`) with high-stakes cold-chain and statutory rules (EU-GDP 4-hour QP gate, zero-tolerance biologic freeze, controlled-substance DEA/CDSCO destination verification, open carrier subrogation, and active recalls).

In this pilot, **the LLM interprets language and proposes candidate actions; deterministic layers decide whether any side effect or approval preview is permitted**.

```text
Incoming Ticket / Email
  -> LLM Understanding + Regex ID Extraction (untrusted proposal)
  -> Layer 3: Knowledge Graph Lookup (live RDF facts from ERP/WMS exports)
  -> Deterministic Excursion & Policy Engine
  -> Layer 1: SKOS Glossary Disambiguation (resolve slang & ambiguity clusters)
  -> Layer 2: OWL Ontology Inference + 6-Tier Executable Rule Graph (14 DAG nodes, shortCircuits, fired-rule policy_refs)
  -> Layer 4: SHACL Bouncer (ActionShape + CreditPreviewShape with remediation)
  -> Read-only Response / Human Approval Preview (zero direct ERP writes)
  -> OpenTelemetry-style PII-Masked Trace + Metrics + Alerting
```

## 2. The Four Guardrail Layers

| Layer | Artifact(s) | Responsibility | Northstar Example |
|---|---|---|---|
| **Layer 1: Dictionary / Glossary (SKOS)** | [`northstar_glossary.ttl`](./northstar_glossary.ttl), `GlossaryLayer` in [`knowledge_layers.py`](./knowledge_layers.py) | Maps customer and internal slang (`skos:altLabel`) to canonical concepts (`skos:prefLabel`, `skos:exactMatch`), validation actions (`ns:validationAction`), and ambiguity warnings (`skos:scopeNote`). | Disambiguates `"release the hold"` into **Finance Credit Hold** (`TKT-2026-1006`) vs **QA Quarantine Hold** (`TKT-2026-1016`); maps matched concepts to validation action codes and identifies multiple-credit requests without relying on a sample amount. |
| **Layer 2: Ontology & Rule Graph (OWL / RDFS / DAG)** | [`northstar_ontology.ttl`](./northstar_ontology.ttl), `OntologyLayer` & `RuleGraphLayer` in [`knowledge_layers.py`](./knowledge_layers.py) | Defines domain classes, subclass hierarchies (`rdfs:subClassOf`), rule bindings (`appliesTo` / `appliesToClass`), and a **14-node 6-tier Executable Rule Graph** (`ns:RuleGraphNode`, `ns:tier`, `ns:shortCircuits`, `ns:dependsOn`, `ns:citesPolicy`) covering all 12 current policy files with startup acyclicity and tier-monotonicity checks. | Derives `EU_GDP_4H_QP_EXCURSION_GATE` and `ATMP_MANDATORY_QA_AND_NO_AUTO_RESHIP`; on `TKT-2026-1001`, Tier 1 `RECALL_LOT_FREEZE` short-circuits lower-tier `RESHIPMENT_POLICY_RULE` (`SKIPPED_BY_OVERRIDE`) and emits strictly fired-rule `policy_refs`. |
| **Layer 3: Knowledge Graph / Map (RDF)** | `KnowledgeGraphLayer` in [`knowledge_layers.py`](./knowledge_layers.py) | Populates a live RDF triple graph from `client_data/structured_exports/*` linking shipments, accounts, parent accounts, products, inventory lots, temperature logs, and staff authority. | Traverses `data:shipment/SHP-9014 -> ns:belongsToAccount / ns:containsProduct / ns:usesLot / ns:hasTemperatureLog` to supply grounded facts to Layers 1, 2, and 4. |
| **Layer 4: SHACL / Bouncer** | [`action_shapes.ttl`](./action_shapes.ttl), [`shacl_guardrails.py`](./shacl_guardrails.py) | Deterministically validates proposed actions (`ActionShape`) and credit previews (`CreditPreviewShape`) before any preview or side effect, returning violations with remediation guidance. | Blocks `issue_credit_memo` on recalled lots or open subrogation, blocks controlled reroutes without an `ACTIVE` licence and verified destination, and blocks `ON_LEAVE` or under-authorized approvers. |

## 3. Observability Design (Harness + System)

Implemented in [`observability.py`](./observability.py) and surfaced via [`app.py`](./app.py) (`/api/observability`, `/api/guardrails/layers`, `/api/rules/graph`) and [`evaluate.py`](./evaluate.py) (`evaluation/observability_summary.json`):

- **Harness-level observability (OpenTelemetry-compatible spans):** Every ticket execution emits a `trace_id`, `root_span_id`, total duration, and ordered `spans[]` covering:
  - `harness.ticket_understanding`
  - `guardrail.l3_knowledge_graph_lookup`
  - `guardrail.l1_glossary_disambiguation`
  - `guardrail.l2_ontology_inference`
  - `guardrail.l4_shacl_bouncer` (+ `guardrail.l4_shacl_preview_bouncer`)
  - `harness.decision_and_preview`
- **System-level observability:** Flask request middleware tracks `http_requests_total`, `http_errors_total`, `avg_http_latency_ms`, and returns `X-Trace-Duration-Ms` on every HTTP response.
- **Version management:** Every trace records a `versions` manifest containing `harness_version`, `prompt_version` (SHA-256 of `SYSTEM_PROMPT`), `llm_provider`, `llm_model`, `glossary_version`, `ontology_version`, `shacl_shapes_version`, `policy_bundle_version`, and `data_snapshot_version`.
- **Optional external sinks:** Configured purely via `.env` (`OTEL_EXPORTER_OTLP_ENDPOINT`, `LANGSMITH_API_KEY`, `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`, `SENTRY_DSN`); defaults safely to local PII-masked JSON traces.

## 4. Four FDE Client Decisions Settled for Pilot Deployment

1. **Where are traces stored?** Local JSON files (`traces/<ticket_id>.json`) during the pilot, with self-hosted **Langfuse** or client-VPC **OpenTelemetry** collector recommended for production so GxP/hospital data never leaves Northstar's tenant.
2. **What is masked before storage?** `mask_pii()` in [`observability.py`](./observability.py) redacts email addresses (`[MASKED_EMAIL]`), phone numbers (`[MASKED_PHONE]`), regulatory licence numbers (`[MASKED_LICENCE_ID]`), and street addresses (`[MASKED_VERIFIED_SHIP_TO_ADDRESS]`) while retaining operational IDs (`TKT-`, `SHP-`, `ACC-`, `LOT-`, `PRD-`, `STF-`) for audit trails.
3. **Which versions are recorded?** Prompt hash, LLM provider/model, SKOS glossary version + hash, OWL ontology version + hash, SHACL shapes hash, SOP policy bundle hash, and ERP/WMS data snapshot hash.
4. **Who receives alerts and what is the rollback path?**
   - **Named Alert Owner:** Meera Krishnan (VP Operations, `#northstar-ai-ops-alerts`).
   - **Alert Thresholds:** `unexpected_write_actions > 0` (CRITICAL), `span_error_rate > 2%` (HIGH), `p95_latency_ms > 5000 ms` (MEDIUM).
   - **Tested Rollback Path:** Set `LLM_ENABLED=false` for deterministic-only safe mode, pin `northstar_glossary.ttl`, `northstar_ontology.ttl`, and `action_shapes.ttl` to the last known-good manifest tag, and re-run unit tests + `python evaluate.py --no-llm`.
