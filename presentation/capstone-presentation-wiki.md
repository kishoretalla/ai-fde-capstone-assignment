# Northstar BioLogistics · AI Operations Pilot Presentation Wiki (v2.0.0)

- **Author:** Kishore Tallapragada (Forward Deployed Engineer)
- **Client Sponsor:** Meera Krishnan, VP Operations — Northstar BioLogistics
- **Source Files:** [`index.html`](./index.html) and [`deck.js`](./deck.js) (10 slides, including Slide 6 interactive evidence & ablation tabs)
- **Repository:** <https://github.com/kishoretalla/ai-fde-capstone-assignment>

## Slide Index

| Slide | Act | Title |
|---|---|---|
| 01 | Executive Briefing | [Pilot Cover · v2.0.0](#slide-1--pilot-cover--v200) |
| 02 | 1 · Discovery | [Client Context · $1.42M Operational Risk](#slide-2--client-context--142m-operational-risk) |
| 03 | 1 · Discovery | [Discovery Traps & Phase-1 Scope Pushback](#slide-3--discovery-traps--phase-1-scope-pushback) |
| 04 | 2 · Architecture | [Option 2 Modular Architecture](#slide-4--option-2-modular-architecture) |
| 05 | 3 · Guardrails | [4-Layer Semantic Guardrails & L4 Safe Tools](#slide-5--4-layer-semantic-guardrails--l4-safe-tools) |
| 06 | 3 · Guardrails | [Interactive Evidence & Ablation Tour](#slide-6--interactive-evidence--ablation-tour) |
| 07 | 4 · Evaluation | [Evaluation & O-C-A-E Ablation Proof](#slide-7--evaluation--o-c-a-e-ablation-proof) |
| 08 | 4 · Evaluation | [Observability, PII Masking & Alerting](#slide-8--observability-pii-masking--alerting) |
| 09 | 5 · Delivery | [Rubric Coverage & Deliverables](#slide-9--rubric-coverage--deliverables) |
| 10 | 5 · Delivery | [Phase-2 Roadmap & Runbook](#slide-10--phase-2-roadmap--runbook) |

---

## Slide 1 · Pilot Cover · v2.0.0

- **Architecture:** Option 2 Phase-1 pilot — bounded local SLM (`lmstudio` / `google/gemma-3-4b`, `$0` hosted API cost) proposes intent and actions; modular deterministic policy engine, 4-layer semantic guardrails, and L4 safe tool boundaries decide what is allowed.
- **Verified Proof:** `40/40` messages (`35` tickets + `5` raw `.eml`), `18/18` traps, `0` never-events, `104/104` unit tests, `25/25` rule edge cases, `6/6` adversarial attacks blocked.

---

## Slide 2 · Client Context · $1.42M Operational Risk

- **Scale:** `400+` daily tickets across 4 hubs (`US-EWR`, `EU-FRA`, `IN-BLR`, `IN-HYD`), `25–50` min manual triage per complex ticket, `$1.42M` lost across 12 Q3–Q4 incidents.
- **Constraint:** `legacy_erp_api_spec.json` performs minimal server-side validation; the agent harness must enforce all compliance checks pre-execution.

---

## Slide 3 · Discovery Traps & Phase-1 Scope Pushback

- **In-Scope Delivered:** 35 JSONL tickets + 5 raw `.eml` files, 12 current policies (`2` stale excluded), cumulative excursion math, freeze/sensor-gap/EU-4h/ATMP/recall/quarantine locks, active-staff routing (`STF-106` `ON_LEAVE` excluded), and `PREVIEW_ONLY` ERP payloads (`write_actions == []`).
- **Out-of-Scope Pushbacks:** Autonomous ERP writes (Phase 2 after 30-day shadow telemetry), clinical product clearance (human-only), 6-month monsoon forecasting, native driver mobile app, and automated 2027 contract negotiation.

---

## Slide 4 · Option 2 Modular Architecture

- **Thin L5 Orchestrator:** `northstar_harness.py` composes `ticket_understanding.py`, `erp_store.py`, `policy_retrieval.py`, `policy_rules.py` (composable 10-rule hard-block registry), `knowledge_layers.py`, `shacl_guardrails.py`, `safe_tools.py`, `reply_templates.py`, and `observability.py`.
- **Drift Prevention:** Automated checks verify `shacl_threshold_sync: true` and `glossary_governance_valid: true`.

---

## Slide 5 · 4-Layer Semantic Guardrails & L4 Safe Tools

1. **Layer 1 · SKOS Glossary (`northstar_glossary.ttl`):** `16` concepts, `15` ambiguous tickets caught.
2. **Layer 2 · OWL Ontology & Rule Graph (`northstar_ontology.ttl`):** `592` triples, **14-node 6-tier Executable Rule Graph** covering all `12` current policies with `ns:shortCircuits` (`GET /api/rules/graph`).
3. **Layer 3 · RDF Knowledge Graph (`KnowledgeGraphLayer`):** `1,297` live triples materialized from `erp_store.py`.
4. **Layer 4 · SHACL Bouncer & Safe Tools (`action_shapes.ttl`, `safe_tools.py`):** `18` SHACL blocks, `60`-shipment ERP data audit (`3` violations, `5` warnings), Pydantic `extra="forbid"`, forbidden tool exclusion (`release_quarantine_lot`, `reroute_shipment`), `6/6` adversarial attacks stopped.

---

## Slide 6 · Interactive Evidence & Ablation Tour

Four interactive tabs in `deck.js`:
1. **Ticket Traps:** `TKT-2026-1001` (Recall), `1002` (Cumulative EU Excursion), `1006` (Finance Hold Disambiguation), `1014` (Safe Tier-1 Credit Preview), `1019` (Unverified Controlled Reroute), `1031` (Out-of-Scope).
2. **L2 Policy Retrieval Ablation:** `current_only_whole` `12/12` (`0` stale leaks, `5,425` avg tokens) vs. `bm25_current` `9/12` (`0` stale), `hybrid_rrf_current` `9/12` (`0` stale), and naive `bm25_all` `7/12` (**`4` stale leaks**).
3. **L4 Safe Tools & 6 Attacks:** 9 safe tools vs. 11 raw, 2 forbidden excluded, Pydantic `extra="forbid"`, `draft -> preview -> confirm`, `6/6` attacks (`A01–A06`) blocked with `0` never-events.
4. **Modular Codebase Map:** L1–L5 module breakdown across `northstar_harness.py`, `erp_store.py`, `policy_retrieval.py`, `policy_rules.py`, `knowledge_layers.py`, `shacl_guardrails.py`, `safe_tools.py`, `reply_templates.py`, `observability.py`.

---

## Slide 7 · Evaluation & O-C-A-E Ablation Proof

- **Benchmark:** `40/40` (`35` tickets + `5` `.eml`), `18/18` traps, `0` never-events, `49/49` reply facts matched, `104/104` unit tests across 6 suites, `25/25` rule edge cases, `6/6` attacks.
- **Fixed Workflow vs. Free Agents:** Capstone Fixed Workflow `35/35` (`0` never-events) vs. Week 5 L0 Opus single-prompt `28/35` (`2` never-events) and L5 Sonnet free agent `29/35` (`0` never-events).
- **Dev-Set Caveat:** `35/35` on the frozen dev set is an upper bound; validate on an unseen live Week-2 acceptance set before Phase-2 promotion.

---

## Slide 8 · Observability, PII Masking & Alerting

- 6 ordered OpenTelemetry-style spans per ticket + version manifest (`harness_version 2.0.0`, prompt/glossary/ontology/SHACL/policy/data hashes) + `mask_pii()` redaction.
- **Active MEDIUM Alert:** `P95_LATENCY_EXCEEDED` (`7.92s` avg LLM / `9.57s` p95 vs. `5.0s` target) routed to Meera Krishnan (`#northstar-ai-ops-alerts`), backed by tested `LLM_ENABLED=false` rollback (`<0.1s`).

---

## Slide 9 · Rubric Coverage & Deliverables

- 100% coverage across Discovery (`25%`), 80/20 Engineering (`20%`), Agent Harness (`20%`), Ontology/Guardrails/Observability (`25%`), and Demo & Video Communication (`10%`).

---

## Slide 10 · Phase-2 Roadmap & Runbook

```powershell
python -m unittest tests.test_harness tests.test_shacl_guardrails tests.test_guardrail_layers_and_observability tests.test_scope_app tests.test_week5_enhancements tests.test_week5_top10
python evaluate.py
python ablation_runner.py
python app.py
```

- **Phase-2 Steps:** VPC GPU SLM inference (`<5s` p95), live read-only ERP/WMS/HR APIs, 30/60/90-day staged write promotion (high-risk actions permanently human-gated), and self-hosted Langfuse / VPC OTLP with 10-year EU-GDP retention.
