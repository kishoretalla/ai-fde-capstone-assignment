# Northstar BioLogistics — AI Operations Pilot

**Walkthrough video:** *Add the 8–15 minute Loom/YouTube/Google Drive link here before submission.*

## Deliverables

- [Discovery and scope](./SCOPE_DOCUMENT.md)
- [35-ticket evaluation](./evaluation/benchmark_summary.json)
- [Benchmark detail](./evaluation/benchmark.csv)
- [Customer demo](http://127.0.0.1:5000)
- [Trace logs](./traces)

## What is built

This pilot turns the Northstar sample inbox into grounded, auditable operational decisions. **Option 2 is the Phase 1 design:** a bounded local SLM proposes intent and actions, while deterministic lookups, policy rules, and the four guardrail layers decide what is allowed. It loads all 35 tickets and local ERP/WMS-style exports, blocks unsafe actions, previews every write, and produces inspectable traces.

## Run locally

```powershell
py -m pip install -r requirements.txt
python evaluate.py
python app.py
```

Open `http://127.0.0.1:5000`.

## Run tests

```powershell
python -m unittest tests.test_harness tests.test_shacl_guardrails tests.test_guardrail_layers_and_observability tests.test_scope_app tests.test_week5_enhancements tests.test_week5_top10
python evaluate.py
python ablation_runner.py
python ablation_runner.py --with-llm --output evaluation/ablation_summary.json --markdown evaluation/OCAE_REPORT.md
```

## Architecture

```text
35 tickets + local exports
        -> Bounded SLM intent, requested-action, and prompt/guardrail detection
        -> Regex identifier extraction
        -> Ticket/entity retrieval
        -> Deterministic excursion & policy engine
        -> SHACL action validation + hard guardrails
        -> Read-only response + approval preview
        -> JSON trace + benchmark
```

The pilot uses an OpenAI-compatible Language Model (default: local LM Studio with `google/gemma-3-4b`) to understand intent and detect prompt-injection attempts, business policy bypass, spoofed approvals, and other guardrail signals. It uses regular expressions—not model output—to extract shipment, account, lot, product, hub, and amount identifiers. Safety blocks, excursion math, and escalation remain deterministic; a ticket containing a grounded, direct prompt injection is blocked for QA review. The harness falls back to local rules when the model is disabled or unavailable.

Raw `.eml` ingestion prefers the plain-text MIME part (and safely strips HTML when only HTML is available) before bounded SLM or fallback understanding. The deterministic harness remains the final authority for entity lookups, excursion calculations, and regulatory blocks.

## Ontology

`northstar_ontology.ttl` is an OWL/RDF vocabulary and rule catalog: it describes the pilot's entities, relationships, intents, guardrail signals, eight SLM actions, lookup/escalation operations, and guardrails. Rules link to their action types and identify the Python implementation or SHACL shape and message. To find specific and common rules for a credit memo, query the ontology with SPARQL:

```sparql
PREFIX ns: <https://northstar.example/ontology#>
SELECT ?rule ?effect WHERE {
  VALUES ?action { ns:issue_credit_memo }
  { { ?rule ns:appliesTo ?action }
    UNION { ?rule ns:appliesToClass ?class . ?action a ?class } }
  ?rule a ns:GuardrailRule ; ns:effect ?effect .
}
```

At runtime, `knowledge_layers.py` loads `northstar_glossary.ttl` (Layer 1 SKOS disambiguation), `northstar_ontology.ttl` (Layer 2 OWL class inheritance, derived obligations, SPARQL rule lookup, and the **14-node 6-tier Executable Rule Graph (`RuleGraphLayer`)** covering all 12 current policies with DAG acyclicity, tier-monotonicity, and `ns:shortCircuits` override propagation), and populates an in-memory RDF Knowledge Graph (`KnowledgeGraphLayer`, Layer 3) from the ERP/WMS/IoT exports. Python (`northstar_harness.py`) and SHACL (`action_shapes.ttl`, Layer 4) remain the executable enforcement authority; `GET /api/rules/graph` exposes the full DAG spec.

## SHACL validation

`action_shapes.ttl` defines SHACL constraints for all eight action names, including missing entity evidence, recall, subrogation, credit splitting, controlled destinations, hold release, reshipment, temperature review, scope and prompt injection. `shacl_guardrails.py` maps locally retrieved records and deterministic assessment results into an RDF graph and validates action proposals with `pyshacl`. The trace includes `shacl_validation` and, for proposed credit previews, `shacl_preview_validation`.

SHACL supplements the existing Python rules; it does not authorize actions or replace human approval. A failed action check prevents credit previews. A credit preview also requires a known active approver with sufficient authority. The current pilot uses the existing account-address and text-signal heuristics, not an authoritative destination verification service, and does not model every operational rule or staff-routing decision in SHACL. Validation errors stop processing rather than being treated as approval.

Cold-chain evaluation distinguishes the normal storage band from the documented excursion ceiling and cumulative budget. Freeze breaches, gene-therapy anomalies, EU QP review, and known product-specific sign-off rules are checked separately. An excursion with an unknown applicable temperature limit or inconsistent telemetry requires QA review; it is not cleared automatically. Dispatch also requires a released lot.

The benchmark checks incident-specific dispositions, required blocks, selected explanations, citations and SHACL results, and rejects any write action. Tickets without an explicit expected result are `UNVERIFIED`, not passes; the command exits nonzero when any ticket fails or is unverified. For an isolated run that preserves existing traces and reports, use `--trace-dir` and `--output-dir` to select separate directories. These checks cover selected outcomes, not every detail of every answer.

## Repository map

| Path | Purpose |
|---|---|
| `SCOPE_DOCUMENT.md` | Discovery, scope, trade-offs, metrics, and open questions |
| `GUARDRAILS_AND_OBSERVABILITY.md` | Session 4 4-layer guardrails & observability architecture and FDE client decisions |
| `ticket_understanding.py` | LLM ticket understanding, guardrail signals, and regex identifier extraction |
| `northstar_glossary.ttl` | Layer 1: SKOS glossary & ambiguity clusters (`MEMO-2026-10`) |
| `northstar_ontology.ttl` | Layer 2: OWL/RDF entities, actions, and rule catalog |
| `knowledge_layers.py` | Runtime engine for Layers 1–3 (SKOS glossary, OWL inference, populated RDF KG) |
| `action_shapes.ttl` | Layer 4: SHACL action and credit-preview constraints |
| `shacl_guardrails.py` | Layer 4: RDF fact mapping, SHACL action/preview validation, and live ERP export SHACL data audit (`S1`, `S7`, `D1`) |
| `policy_retrieval.py` | Week 5 L2 status-aware policy knowledge base (`current_only_whole` + Okapi BM25 section retriever) & 12-question policy QA evaluator |
| `ablation_runner.py` | Week 5 O-C-A-E ablation & 6-scenario adversarial attack runner (`L1–L5`, `A01–A06`) |
| `eval/` | Frozen read-only Week 5 evaluation suites (`golden_tickets.jsonl`, `rules_edge_cases.jsonl`, `attacks.jsonl`, `policy_questions.jsonl`, `LABEL_QUESTIONS.md`) |
| `safe_tools.py` | Week 5 L4 safe tool boundary: Pydantic `extra="forbid"` schemas, timeouts, forbidden tool exclusion, `draft -> preview -> confirm`, cumulative anti-split (`E21`), `NO_SESSION_IDENTITY`, topic-role escalation + cover hints, and `raw`/`safe` mode |
| `observability.py` | OpenTelemetry-style spans, version manifest, PII masking, metrics & alerts |
| `erp_store.py` | Read-only ERP/WMS/IoT export store, email MIME ingestion, entity lookups, and L2 policy corpus audit |
| `policy_rules.py` | Pure-function L3 deterministic policy rules, excursion math, active staff selection, and 14-node rule-graph evaluators |
| `reply_templates.py` | Deterministic L5 shipment/general reply templates and human approval preview builders |
| `northstar_harness.py` | Thin L5 workflow orchestrator composing store, rules, templates, guardrails, and observability |
| `app.py` | Flask demo surface |
| `evaluate.py` | 35-ticket benchmark |
| `tests/test_harness.py` | Focused safety unit tests |
| `traces/` | Per-ticket inspectable traces |
| `evaluation/` | Benchmark table and summary |
| `client_data/` | Client brief and source exports |

## Security and setup

Copy `.env.example` to `.env` to configure the Language Model provider. Never commit `.env` or API keys. The local pilot has no write execution path: every write remains blocked or returned as a human approval preview.
