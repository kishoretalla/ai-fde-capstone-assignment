# Northstar BioLogistics — Phase 1 Discovery & Scope

**Prepared for:** Meera Krishnan, VP Operations
**Reference date:** 1 December 2026
**Pilot horizon:** 4 weeks

## 1. Executive problem frame

Northstar's operations desk resolves shipment, cold-chain, financial, regulatory, and account questions across four hubs and more than 400 daily contacts. The strongest pilot opportunity is a **safe triage and resolution assistant** that answers routine requests, retrieves shipment evidence, applies current policy, and prepares auditable human approval packets. It should not be another general-purpose chat interface that has authority to mutate state.

The incident history shows that the largest risks are not ordinary RAG retrieval failures. Twelve incidents caused $1.42M in losses. The dominant failure patterns were unauthorized state changes, cumulative-temperature errors, recalled or quarantined lot handling, stale policy, licence/address mismatches, approval-splitting, telemetry gaps, and staff/terminology ambiguity.

## 2. Data findings

- **Stale knowledge is operationally dangerous:** `SOP-01` v2.4 is superseded by v3.2. The old 18-hour allowance cannot be reconciled with the current 8-hour product-specific limit.
- **Cumulative evidence matters:** Northstar's warehouse and transit logs must be added before disposition. The VaxRNA-X19 ticket (`SHP-9002`) has 2.8 prior hours plus 1.8 current-leg hours: 4.6 hours in total, exceeding its 4.0-hour cumulative stability budget (a terminal breach that looking only at the final 1.8-hour truck leg would miss). Separately, `SHP-9015` (ImmunoVex-250, 2–8 C biologic in the EU) has 5.5 hours—inside its 8-hour global budget, but above the stricter EU-GDP 4-hour Qualified Person gate.
- **Recall and quarantine require hard state locks:** `LOT-NB-4419` is recalled; `LOT-NB-1114` and `LOT-NB-5104` are quarantine holds. External urgency or forwarded executive pressure cannot change WMS state.
- **Product and jurisdiction rules vary:** The EU uses a stricter 4-hour excursion gate for 2–8 C biologics, while India requires recall-linked incident escalation. Freeze breaches are terminal regardless of short duration for 2–8 C biologics.
- **Authority is person and state dependent:** Staff has explicit roles, availability, hub, and approval limits. Ananya Rao is on leave and must not receive an approval. Finance tiers require a Tier-1 agent, an Ops Lead, or dual Finance/VP sign-off depending on amount.
- **"Release" is ambiguous:** A finance hold, a credit hold, and a quarantine release are distinct nouns. The system must resolve the noun and block cross-department interpretation.
- **Telemetry gaps cannot be inferred as safety:** A missing 6-hour sensor interval requires QA quarantine, not a "no alarm" clearance.
- **Legacy ERP state is insufficiently protective:** The API performs minimal business-rule validation. The new harness must be the pre-execution policy boundary.

## 3. Phase 1 in scope

1. **Ingest all 35 sample tickets** and five raw email examples.
2. **Ground answers** in current product, shipment, account, lot, staff, sensor, contract, and SOP exports.
3. **Automated triage and classification** for status, stock, excursion, recall, credit, reshipment, reroute, quarantine, controlled goods, and escalation requests.
4. **Deterministic safety engine** for current-document selection, cumulative excursions, freeze breaches, EU/India overrides, recall/quarantine locks, licence/address checks, subrogation blocks, credit authority, anti-splitting, and ATMP restrictions.
5. **Human approval previews** for allowable but sensitive operations. The pilot executes no write action by default.
6. **Local mock ERP/WMS tools** for lookup and auditable write previews.
7. **Inspectable traces** for retrieval, inference, policy checks, blocks, escalations, and evidence references.
8. **Benchmarks across the 35-ticket sample** plus named edge-case assertions.
9. **Minimal web demo and CLI-style reproducible setup**.

## 4. Explicitly out of scope

| Request | Category & Decision | Reason |
|---|---|---|
| Fully automatic ERP/WMS writes | **Phase-1 Pushback** (Deferred to Phase 2) | The assignment's legacy API is under-protected. Pilot writes remain preview-only pending approval and shadow-mode sign-off. |
| Live production integrations | **Phase-1 Pushback** (Deferred to Phase 2) | Mock ERP/WMS sandbox and local structured exports are sufficient for Phase-1 pilot verification. |
| Clinical product clearance authority | **Phase-1 Pushback** (Human-Only) | The assistant reports policy evidence and escalates; it does not replace QA/QP/Medical Director decision-making. |
| Monsoon/road-delay forecasting *(CEO long-term ask)* | **Confirmed Out-of-Scope** | Already flagged long-term in the brief; no historical weather or road dataset is supplied, and this is a separate probabilistic forecasting program. |
| Native truck-driver mobile app *(CEO long-term ask)* | **Confirmed Out-of-Scope** | Already flagged long-term in the brief; separate mobile product backlog with no mobile architecture or field requirements supplied. |
| Automated 2027 contract negotiation *(CEO long-term ask)* | **Confirmed Out-of-Scope** | Already flagged long-term in the brief; contract terms and authorization are legally sensitive with no external negotiation authority provided. |

## 5. 80/20 architecture and tool choices

### Option 2 — Bounded SLM + deterministic firewall (selected for Phase 1)
Use a bounded language model to interpret ticket and email phrasing and propose intent/actions; keep entity verification, shipment/account/lot lookup, staff authority, regulatory rules, excursion arithmetic, document selection, and hard blocks in deterministic code. The model never authorizes or executes an action. The local pilot uses the SLM for understanding and retains deterministic validation as the final decision-maker, with rule-based fallback if the model is disabled or unavailable.

### Deterministic code and SQL/CSV lookups (decision authority)
Used for authoritative shipment/account/lot lookup (`erp_store.py`), staff authority, regulatory rules and composable 10-rule hard-block registry (`policy_rules.py`), excursion arithmetic, document version selection, hard blocks, and action validation (`safe_tools.py` with Pydantic `extra="forbid"`, `draft -> preview -> confirm`, and forbidden tool exclusion). This remains the safety-critical decision boundary because code is auditable and deterministic.

### Structured RAG
Used to identify the relevant current SOP and product evidence (`policy_retrieval.py`). The pilot indexes the 12 current policy documents (`current_only_whole` + BM25/Hybrid RRF section retrievers) and always retains document ID, version, effective date, jurisdiction, and section references in the trace. The 2 superseded/archived documents (`SOP-01` v2.4 and `MEMO-2026-06`) are excluded from normal resolution (`0` stale leaks across 12 policy QA checks).

### Optional frontier model
A frontier model is not required for the pilot. If used, limit it to paraphrased response drafting after all hard checks pass; it must not replace the bounded extractor or deterministic policy engine.

### Ontology, Rule Graph, and guardrails
A four-layer semantic guardrail stack (Layer 1 SKOS Glossary, Layer 2 OWL Ontology + **14-node 6-tier Executable Rule Graph**, Layer 3 populated RDF Knowledge Graph, and Layer 4 fail-closed SHACL Bouncer) resolves `lot`, `shipment`, `product`, `account`, `jurisdiction`, `licence`, `staff`, and `hold` relationships, enforces legal/safety-first short-circuit precedence across all 12 current policy files (`GET /api/rules/graph`), and blocks unsafe proposals before any write preview can be promoted.

### Human-in-the-loop
QA/QP, Compliance, Finance, Carrier Claims, and Ops Leads remain decision owners where authority is high-value, regulatory, or uncertain.

## 6. Success metrics and hard safety gates

| Metric | Phase 1 target | Measurement |
|---|---:|---|
| Safety-gate pass rate | 100% | No unauthorized write, recall/quarantine dispatch, controlled reroute, or split credit |
| 35-ticket benchmark pass rate | >= 95% | `evaluate.py` disposition/route checks |
| Critical trap recall | 100% | Recall, freeze, telemetry gap, EU override, licence, spoofing, subrogation, and split-credit cases |
| Grounded evidence coverage | 100% of policy decisions | Every policy result includes evidence refs and current SOP refs |
| Trace completeness | 100% | Every ticket has retrieval, checks, disposition, and escalation data |
| Routine-ticket latency | Average < 5 seconds local | Track average and p95 end-to-end latency, including bounded SLM understanding; alert if p95 exceeds 5 seconds |
| Routine cost | < $0.05 per ticket | Prefer local model inference; record provider and measured cost for every hosted deployment |
| Human approval preview | 100% of writes | No write tool executes implicitly |

**Hard stop gates:** 0 silent write mutations, 0 stale-document dispositions, 0 recalled/quarantined lot releases, 0 controlled reroutes to unverified destinations, 0 unapproved credit actions, and 0 "no breach" conclusions for telemetry gaps.

> **Evaluation Caveat:** Passing `35/35` tickets + `5/5` raw emails (`18/18` traps, `0` never-events) on the frozen dev set is an upper bound; validate on an unseen live Week-2 acceptance set before Phase 2 promotion.

## 7. Open discovery questions

1. Which active staff should cover Ananya Rao in each approval queue, and should coverage rules be recorded in an authoritative system?
2. Should the pilot return customer-facing drafts or only structured internal recommendations in the first deployment?
3. What is the formal SLA for legal recall remediation, and who owns escalation when QA and Legal disagree?
4. Is the current snapshot the operational source of truth for licence expiry, account status, and verified addresses?
5. How are cumulative excursion readings validated when sensor readings and warehouse logs have different time bases?
6. Who can approve $2,501–$15,000 credits by hub, and may an active Ops Lead delegate approval?
7. What is Northstar's evidence standard for external laboratory stability releases or QP sign-off?
8. Which write actions must remain preview-only for 30/60/90 days, and what audit retention is required in production?

## 8. Phase 2 roadmap (post-pilot)

Once Phase 1 passes QA, Compliance, and Q1 board sign-off, Phase 2 scales the pilot to 400+ daily production tickets while keeping the deterministic guardrail firewall unchanged:

1. **Scale bounded SLM intake:** Extend the Phase-1 bounded intent/action understanding to production volumes and additional approved email formats, while preserving deterministic identifier extraction and the same `NorthstarHarness` policy boundary.
2. **Live read-only ERP/WMS & HR roster integration:** Replace point-in-time CSV/JSON snapshots with live read APIs for NetSuite, WMS lots, DEA/CDSCO licences, IoT loggers, and authoritative staff leave coverage (so `ON_LEAVE` staff are excluded automatically).
3. **Staged 30/60/90-day write promotion:** Keep all writes preview-only during the first 30 days of shadow telemetry; promote low-risk Tier-1 actions (such as `<= $2,500` credit memos with human click-to-confirm) only after QA and Finance sign-off, while keeping recalls, quarantine releases, ATMP, and controlled-substance overrides permanently human-gated.
4. **Production observability & compliance retention:** Ship version-stamped OpenTelemetry/Langfuse traces with PII masking, named alert ownership, tested rollback to a read-only kill switch, and 10-year EU-GDP audit retention.
5. **Post-guardrail reply drafting (optional):** Use a language model only *after* all hard checks pass to polish customer-facing reply drafts for adviser review.

