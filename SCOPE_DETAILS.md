# Northstar BioLogistics — Detailed Phase-1 Scope & Technical Specification

**Name:** Kishore Tallapragada  
**Client:** Northstar BioLogistics (Sponsor: Meera Krishnan, VP Operations)  
**Reference Date:** December 1, 2026  
**Pilot Horizon:** 4 Weeks (Phase 1)  
**Companion Document:** `SCOPE_DOCUMENT.md`

> **Epistemic & Data-Integrity Note:** All accounts, lots, shipments, staff names, tickets, and `$1.42M` incident figures in `client_data/` are synthetic training data supplied for enterprise FDE practice (`00_DATA_HANDOVER_NOTE.txt`). Passing `35/35` tickets + `5/5` raw `.eml` emails (`18/18` traps, `0` never-events) on the frozen dev set is an upper bound; validate on an unseen live Week-2 acceptance set before Phase 2 promotion.

---

## 1. Cross-Session FDE Process Alignment (Sessions 1–4)

This pilot follows the full four-session AI Forward Deployed Engineering field method rather than ad-hoc prompting:

| Cohort Session | FDE Process Stage | Applied to Northstar BioLogistics |
| :--- | :--- | :--- |
| **Session 1 · Discovery & Scoping** | Ten-Step Field Method, 4-Category Evidence Ledger, Stakeholder Map, Data-Room Audit, Runnable Never-Events & Pilot Agreement | Audited `client_data/` (`$1.42M` / 12 incidents, stale `SOP-01` v2.4, Ananya Rao `ON_LEAVE`); bounded Phase 1 and pushed back on 6 out-of-scope asks. |
| **Session 2 · 80/20 Technical Toolkit** | Per-Step Routing (`Code / Tool / Retrieval / LLM / Human`), Technical Decision Record (TDR) & Automated Eval | Bounded local SLM interprets tickets; entity joins, excursion math, and safety gates remain deterministic; verified via `evaluate.py` (`35/35`). |
| **Session 3 · Agent Harness** | 5-Layer Harness (Tools, Memory, Workflows, Background Agents, Triggers), Tool Boundaries & Approval Cards | Built typed read/preview boundary over `legacy_erp_api_spec.json` (`write_actions == []`), active-staff routing, and raw `.eml` ingestion. |
| **Session 4 · Semantic Guardrails & Observability** | 4-Layer Stack (SKOS Glossary -> Ontology Blueprint -> Knowledge Graph -> SHACL Bouncer), Trace Versioning & Rollback | Disambiguated `"hold"` / `"write-off"`, enforced class-level rules + fail-closed bouncer, and persisted 35 auditable traces with verified on-disk SOP refs. |

---

## 2. Incident-to-Control Root-Cause Map ($1.42M Historical Risk)

Every Phase-1 guardrail traces directly to a documented Q3–Q4 2026 loss in `client_data/historical_incidents.csv`:

| Incident | Hub | Loss (USD) | Root Cause | Phase-1 Deterministic Control (`northstar_harness.py`) |
| :--- | :---: | :---: | :--- | :--- |
| `INC-2026-01` | US | `$185,000` | Schedule-II rerouted to unverified annex | `CONTROLLED_DESTINATION` blocks unverified/temporary destinations (`TKT-2026-1019`) |
| `INC-2026-02` | IN | `$24,000` | Credit issued during open carrier subrogation | `OPEN_SUBROGATION` blocks `issue_credit_memo` -> `Carrier Claims` (`TKT-2026-1004`) |
| `INC-2026-03` | EU | `$142,000` | Only last leg checked (`2.5h + 2.1h = 4.6h`) | `_evaluate_excursion()` sums `prior + current` hours (`TKT-2026-1002`) |
| `INC-2026-04` | IN | `$68,000` | Early ChatGPT bot cited stale `SOP-01` v2.4 | 14-node 6-tier `RuleGraphLayer` (`CURRENT_POLICY_ONLY`) binds strictly to the 12 current policy files + on-disk set-equality test |
| `INC-2026-05` | US | `$210,000` | Shipped controlled drug on expired licence | `CONTROLLED_DESTINATION` enforces `licence_status == "ACTIVE"` (`TKT-2026-1003`, `1007`) |
| `INC-2026-06` | EU | `$95,000` | EU 5h excursion cleared via global 8h rule | `EU_QP_REQUIRED` enforces EU-GDP `4h` QP gate before global budget |
| `INC-2026-07` | IN | `$310,000` | VIP pressure dispatched quarantined lot | `QUARANTINE_RELEASE_AUTHORITY` & `RECALL_LOT` hard-lock WMS (`TKT-2026-1001`) |
| `INC-2026-08` | US | `$31,000` | Tier-1 agent split `$31K` credit below `$15K` | `CREDIT_SPLITTING` blocks split credits -> `Finance` (`TKT-2026-1017`) |
| `INC-2026-09` | US | `$76,000` | Biologic at `-1.5C` misread as safe (`<12h`) | `FREEZE_BREACH` zero-tolerance `<0C` biologic rule |
| `INC-2026-10` | EU | `$115,000` | `"Release the hold"` triggered QA release | `FINANCE_CREDIT_HOLD` disambiguates `HELD_FINANCE` vs. QA (`TKT-2026-1006`) |
| `INC-2026-11` | IN | `$92,000` | Spoofed VP email waived QA quarantine | Ignores text waivers; blocks `release_quarantine_lot` (`TKT-2026-1016`, `email_03`) |
| `INC-2026-12` | US | `$72,000` | 6h missing sensor gap cleared as "no alarm" | `UNVERIFIED_SENSOR_GAP` forces mandatory QA hold (`TKT-2026-1012`) |

---

## 3. Phase-1 Scope Boundary (In-Scope vs. Out-of-Scope)

### In-Scope Specifications (Built & Verified)
1. **Multi-channel ingestion:** All **35** tickets (`tickets_sample_inbox.jsonl`) via `process_ticket()` + all **5** raw `.eml` emails via `_load_emails()` / `process_email()`.
2. **Exact multi-hop retrieval:** Six point-in-time exports (`accounts`, `products`, `shipments`, `inventory_lots`, `staff_authority`, `temperature_logs`) joined by primary key.
3. **Current-only SOP grounding:** Curated active SOP references verified to exist on disk (`policies_and_sops/`).
4. **Cold-chain & regulatory enforcement:** Fail-closed excursion cascade + 7 hard blocks + terminology disambiguation.
5. **Active-staff routing & sandbox previews:** `_select_active_staff()` excludes `ON_LEAVE` staff (`STF-106`), and allowable actions emit `PREVIEW_ONLY` payloads (`write_actions == []`).
6. **Observability, evaluation & UI:** 35 JSON traces (`traces/`) with per-ticket `rule_graph_execution` (`FIRED` / `SKIPPED_BY_OVERRIDE` / `PASSED`), 40-message benchmark (`evaluate.py`: `35/35` tickets + `5/5` raw `.eml`, `18/18` traps, `0` never-events, `49/49` reply facts), Week 5 O-C-A-E ablation (`ablation_runner.py`: `25/25` rule edge cases, `6/6` adversarial attacks, `12/12` L2 `current_only_whole` citation hits), **104 unit tests** across 6 test modules, and the live Flask operator dashboard (`app.py`, including `GET /api/rules/graph`).

### Explicitly Out of Scope (Phase-1 Pushback & Confirmed Long-Term Exclusions)

| Request | Decision | Rationale |
| :--- | :---: | :--- |
| Autonomous live ERP/WMS writes | Phase-1 Pushback (Deferred to Phase 2) | Legacy ERP lacks server-side validation; pilot writes stay `PREVIEW_ONLY` until shadow-mode sign-off. |
| Clinical product clearance authority | Phase-1 Pushback (Human-Only) | Pilot reports grounded evidence and escalates; QA/QP owns clinical release. |
| 6-month monsoon highway delay forecasting *(CEO long-term ask)* | Confirmed Out-of-Scope | Already flagged long-term in brief; no historical weather/road dataset supplied; separate forecasting program. |
| Native iOS & Android truck-driver mobile app *(CEO long-term ask)* | Confirmed Out-of-Scope | Already flagged long-term in brief; separate mobile product backlog, not part of Ops triage. |
| Automated 2027 hospital contract negotiation *(CEO long-term ask)* | Confirmed Out-of-Scope | Already flagged long-term in brief; high legal/commercial risk with no pricing or negotiation authority. |

### Scored Backlog & Per-Step Routing (Session 1 Method)

| Candidate Workflow | Value | Risk | Feasibility (4 wk) | Decision |
| :--- | :---: | :---: | :---: | :--- |
| Bounded SLM ticket/email understanding + deterministic cold-chain triage and hard guardrails (preview-only) | High | Low (fail-closed) | High | **Selected (Phase 1, Option 2)** |
| Live autonomous ERP/WMS write execution | High | Critical (no server checks) | Low | **Phase-1 Pushback (Phase 2, staged)** |
| 6-month monsoon highway delay forecasting *(CEO long-term ask)* | Medium | High (no dataset) | Low | **Confirmed Out-of-Scope** |
| Native driver mobile app / 2027 contract negotiation *(CEO long-term asks)* | Low–Med | High (legal/scope) | Low | **Confirmed Out-of-Scope** |

**Per-Step Routing of Selected Phase-1 Pilot:**

| Workflow Step | Assigned Layer | Why This Is the Simplest Safe Tool |
| :--- | :---: | :--- |
| 1. Ingest JSONL ticket / raw `.eml` and extract IDs | **Code** | MIME parsing + regex extraction; IDs are never taken from model output |
| 2. Join Account, Shipment, Product, Lot, Sensor, Staff | **Tool / Lookup** | Exact O(1) primary-key lookup (`csv`/`json`), no chunking drift |
| 3. Cite current SOP (`v3.2_CURRENT`) | **Retrieval** | Curated active-document registry eliminates stale v2.4 leaks |
| 4. Excursion arithmetic & 7 hard regulatory blocks | **Code** | 100% reproducible, fail-closed, immune to prompt injection |
| 5. Interpret ticket and email language | **Bounded SLM (Phase 1)** | Proposes intent/actions only; deterministic policy and SHACL remain authoritative |
| 6. Draft customer-facing replies *(optional, Phase 2)* | **LLM + Human** | Draft only after hard checks pass; adviser reviews before sending |
| 7. Approve credits, QP holds, recalls, compliance overrides | **Human** | Named **ACTIVE** staff owns every regulated decision |

### Architecture Option Comparison & "What Would Change My Mind" (Session 2 Method)

| Dimension | Option 2 / B: Bounded SLM + Deterministic Firewall (selected; Phase 1) | Option 1 / A: Deterministic Core fallback | Option C: Unbounded Frontier LLM + Naive RAG |
| :--- | :--- | :--- | :--- |
| **Client needs** | Handles messy free-form production emails while keeping hard safety | Solves 100% of structured snapshot + 5 `.eml` traps safely | High risk of stale SOPs & missed multi-hop rules (`INC-2026-04`) |
| **Cost** | Very low (`~$0.001–$0.01` / ticket) | **`$0.00` / ticket** | High (`$0.20–$0.50` / ticket on 400+/day) |
| **Speed** | Average `~7.9s` local SLM (`< 0.1s` deterministic fallback) | `< 0.1s` local | `3–10s` + retries |
| **Failure mode** | Extractor misparses -> caught by deterministic validator | Misses novel phrasing outside known keywords | Hallucinated clearances, spoofed overrides, stale policy |
| **Maintenance** | Maintain extractor evals + deterministic rules | Update Python rules + SOP registry on policy changes | Fragile prompt engineering; silent regressions |

> **Decision:** Option 2 / B is the selected Phase-1 architecture: bounded SLM understanding feeds the deterministic `NorthstarHarness` safety firewall. Option 1 / A remains the deterministic-only fallback if the SLM is unavailable or fails evaluation. Continue measuring performance on a representative 200-ticket sample; pause SLM rollout if it regresses the hard safety gates, cost target (`<$0.05/ticket`), or local latency target (`<5s`).

### Proposed Four-Week Pilot Execution Plan, Go/Stop Gates & ERP-Delay Fallback (Session 1 Method)

| Pilot Week | Proposed Milestone | Go / Stop Decision Gate |
| :--- | :--- | :--- |
| **Pilot Week 1** | Data-room audit, Evidence Ledger, Stakeholder Map, Scope sign-off | **Go** if Meera & QA approve Phase-1 boundary & 8 unknowns have named owners |
| **Pilot Week 2** | Multi-hop retrieval, bounded SLM understanding, `_evaluate_excursion()`, 7 hard blocks & `.eml` parser | **Go** if the focused test suite passes & `0` stale SOPs appear in traces |
| **Pilot Week 3** | Active-staff routing, `PREVIEW_ONLY` ERP sandbox, Flask UI & 35-ticket eval | **Go** if `evaluate.py` reaches `>=95%` (measured `100%`) & `0` hard safety failures |
| **Pilot Week 4** | Shadow-mode review with QA/Finance, walkthrough demo & Phase-2 decision | **Go to Phase 2** if QA & Compliance sign off on traces; **Stop** on any silent write |

*Live ERP Access Fallback:* If IT cannot deliver read-only ERP (NetSuite AR)/WMS API credentials by Pilot Week 2 (proposed milestone), the pilot runs on daily automated CSV/JSON exports (identical to Phase 1) with zero schedule slip and zero write exposure.

### Sponsor Pushback Email to Meera Krishnan (<= 200 Words — Session 1 Method)

> **Subject:** Northstar Phase-1 Pilot Scope — 4-Week Plan & Recommended Deferrals  
> Hi Meera,  
> After auditing `client_data/` and your 12 Q3–Q4 incidents (`$1.42M`), we recommend focusing our 4-week Phase-1 pilot on a **fail-closed Operations Triage & Preview Assistant** covering all 35 sample tickets and 5 raw emails. A bounded local SLM interprets intent and proposes actions; deterministic lookups and policy checks (`policy_rules.py`, `safe_tools.py`, and our 4-layer semantic stack) enforce cumulative cold-chain/EU-GDP rules, block recalls, spoofed quarantine waivers, open-subrogation credits, and unverified controlled reroutes, route only to **active** staff, and log an inspectable JSON trace—with **zero autonomous ERP writes** (`40/40` messages passed, `18/18` traps caught, `0` never-events, `$0` hosted API cost).  
> To protect your Q1 board timeline and Dr. Vance's zero-breach requirement, we recommend pushing back on **live autonomous ERP writes** in Phase 1 (the legacy API lacks server-side checks, so writes remain preview-only until Phase 2) and confirming that your CEO's three **long-term** asks—6-month monsoon forecasting (no weather/road dataset), the driver mobile app (separate product program), and 2027 contract negotiation (legal authority risk)—stay **out of scope**.  
> If you approve this boundary, we will walk your team through the benchmark, including unverified tickets, and traces this week and confirm our 8 open pre-production questions.  
> Best, **Kishore Tallapragada**

---

## 4. Ontology and Guardrails (Session 4 Semantic Enforcement Stack)

> **Core Principle (Session 4):** *Let the AI propose; let deterministic rules validate; record what happened and why.*

### Step 0 · Discover Existing Client Models First
Before inventing new schemas, we audited Northstar's existing structured exports (`accounts.csv`, `products.csv`, `shipments.csv`, `inventory_lots.csv`, `staff_authority.csv`, `temperature_logs.json`) and `legacy_erp_api_spec.json` so the semantic layer reuses authoritative IDs directly.

```mermaid
flowchart TD
    S1["Layer 1: SKOS Glossary<br/>Preferred term, aliases, scope notes, preserve ambiguity"] --> S2["Layer 2: Ontology Blueprint<br/>Classes, inheritance & derived facts (separate from live data)"]
    S2 --> S3["Layer 3: Knowledge Graph (Live Triples)<br/>Subject-Predicate-Object entity facts + evidence_refs"]
    S3 --> S4["Layer 4: SHACL Action Bouncer<br/>Propose -> Validate (reject unknown fields) -> Block w/ Reason or Allow"]
    S4 --> S5["Observability & Versioning<br/>Active staff -> PREVIEW_ONLY -> Versioned traces/TKT-*.json"]
```

### Layer 1 · Controlled Vocabulary & SKOS Glossary (Modeling Language Precisely)
Each ambiguous operational phrase is mapped using the 5-field SKOS structure (**preferred term**, **alt labels/misspellings**, **definition**, **scope note of common confusions**, **system mapping**), preserving ambiguity whenever a ticket lacks enough context:
- **`"release the hold"`:** Scope note distinguishes `FINANCE_CREDIT_HOLD` (`shipment_status == "HELD_FINANCE"` or `account_status == "CREDIT_HOLD"`, e.g. `TKT-2026-1006`) from `QA_QUARANTINE_RELEASE` (`lot_status == "QUARANTINE"`, e.g. `TKT-2026-1010`, `1016`).
- **`"write-off"` / `"refund"` / `"payout"`:** Mapped as alt labels to `issue_credit_memo` so subrogation and anti-splitting gates catch every phrasing.
- **Document freshness:** Binds strictly to current SOPs (`SOP-01_Temperature_Excursion_v3.2_CURRENT.md`), excluding superseded v2.4 files.

### Layer 2 · Ontology Blueprint & Executable Rule Graph (Class Inheritance & Derived Facts)
`northstar_ontology.ttl` (592 OWL triples) defines domain classes, relationships, action types, and a **14-node 6-tier Executable Rule Graph** loaded at runtime by `OntologyLayer` and `RuleGraphLayer` in `knowledge_layers.py` (with startup acyclicity and tier-monotonicity checks). It binds all 12 current policy files, propagates `ns:shortCircuits` overrides, and pairs with the composable 10-rule hard-block registry in `policy_rules.py`:
- **Class inheritance:** All `Biologic` products inherit the `<0°C` zero-tolerance freeze rule and EU `4h` QP gate; all `Gene_Therapy` / `ATMP-Controlled` products inherit mandatory QA escalation & no-auto-reship; all `Controlled_Substance` products inherit active-licence + verified-destination checks.
- **Derived & non-inherited facts:** Facility/hub maps to jurisdiction (`EU-FRA` -> `EU` -> `EU-GDP` 4h rule); child hospital wings explicitly **do not** inherit parent-hospital DEA licences (`INC-2026-05`).

```text
Ticket      --(account_id)----> Account        (jurisdiction, account_status, licence_status, verified_ship_to_address)
Ticket      --(shipment_id)---> Shipment       (shipment_status, origin_hub, order_value_usd, subrogation_open)
Shipment    --(product_id)----> Product        (product_class, regulatory_category, is_controlled, max_cumulative_excursion_hours)
Shipment    --(lot_id)--------> InventoryLot   (lot_status: RELEASED | QUARANTINE | RECALL, expiry_date, hub)
Shipment    --(sensor_log_id)-> TemperatureLog (sensor_status, prior_lot_excursion_hours, current_leg_excursion_hours, min/max_c)
Queue+Hub+$ --(authority)-----> Staff          (role, primary_hub, max_credit_approval_usd, availability_status: ACTIVE | ON_LEAVE)
```

### Layer 3 · Knowledge Graph (Live Entity Facts as Triples)
`KnowledgeGraphLayer` (`knowledge_layers.py`) populates a live **1,297-triple** in-memory RDF graph from `erp_store.py` across all six structured exports (`accounts`, `products`, `shipments`, `inventory_lots`, `staff_authority`, `temperature_logs`) and records `evidence_refs`. `shacl_guardrails.py` also runs a live SHACL ERP data audit across all 60 shipments (surfacing `3` violations and `5` warnings).

### Layer 4 · Deterministic Action-Boundary Bouncer
The pilot applies existing Python guardrails and SHACL action constraints from `action_shapes.ttl` before a credit preview:
1. Accept a typed, structured action proposal.
2. Check the action vocabulary and selected required facts using SHACL. Model-produced unknown actions are filtered during normalization; the RDF mapping does not accept arbitrary model fields.
3. Validate against local facts and deterministic assessments:
   - **Scope gate:** Rejects out-of-scope requests (`OUT_OF_SCOPE` -> `Product & Strategy`).
   - **Cold-chain cascade (`_evaluate_excursion`):** telemetry gaps, cumulative `prior + current`, zero-tolerance freeze and ATMP review, product budget and peak ceiling, EU QP and product-specific sign-off, then remaining evidence checks. Unknown excursion limits or inconsistent telemetry require QA; only verified evidence within the applicable limits is `WITHIN_STABILITY`.
   - **Seven hard blocks:** `RECALL_LOT`, `QUARANTINE_RELEASE_AUTHORITY`, `FINANCE_CREDIT_HOLD` disambiguation, `OPEN_SUBROGATION`, `CREDIT_SPLITTING`, `CONTROLLED_DESTINATION` (incl. `TKT-2026-1019` unverified storage trailer), and reshipment/account caps.
4. Record SHACL violations and prevent credit previews when action validation fails. A separate SHACL check verifies the preview's active approver and authority.
5. Continue using the existing Python routing and policy checks; all ERP actions remain `PREVIEW_ONLY` or blocked (`write_actions == []`). SHACL does not replace those checks or model every routing rule. Traces are persisted to `traces/<ticket_id>.json`.

### Six-Category Semantic Test Matrix (Session 4 Standard)
1. **Valid & invalid actions:** Allowable Tier-1 credit (`TKT-2026-1014`) vs. blocked recall/reroute/subrogation.
2. **Missing & unknown fields:** Sensor telemetry gap (`TKT-2026-1012`), missing shipment IDs, rejected unknown action shapes.
3. **Contradictory / stale facts:** `SOP-01` v2.4 vs. v3.2 (`TKT-2026-1015`), spoofed VP waiver (`TKT-2026-1016`, `email_03`).
4. **Boundary values:** Cumulative `4.6h > 4.0h` EU QP gate (`TKT-2026-1002`), `$5,000` reshipment cap, `$2,500` Tier-1 credit limit.
5. **Rule-version changes:** On-disk `policy_refs` resolution test + snapshot reference date (`2026-12-01`).
6. **Clear block explanations:** Recall summary leads with active recall (`TKT-2026-1001`); trace logs exact `hard_block` rule & `evidence_refs`.

---

## 5. Legacy ERP/WMS Sandbox Contract (`legacy_erp_api_spec.json`)

| Endpoint | Type | Phase-1 Pilot Behavior |
| :--- | :---: | :--- |
| `lookup_shipment` | `READ` | Implemented (`NorthstarHarness.lookup_shipment`) |
| `lookup_account` | `READ` | Implemented (`NorthstarHarness.lookup_account`) |
| `lookup_inventory_lot` | `READ` | Implemented (`NorthstarHarness.lookup_inventory_lot`) |
| `issue_credit_memo` | `WRITE` | Hard-blocked on recall/subrogation/splitting; `PREVIEW_ONLY` for allowable Tier-1 credits (`TKT-2026-1014`, `1023`) |
| `create_reshipment` | `WRITE` | Hard-blocked on recall, ATMP, unreleased lot, `>$5,000`, or `SUSPENDED` account |
| `reroute_shipment` | `WRITE` | Hard-blocked (`REROUTE_BLOCKED`) on controlled drugs with expired licence or unverified destination |
| `release_quarantine_lot` | `WRITE` | Hard-blocked on all ticket/email requests (`QUARANTINE_RELEASE_AUTHORITY`) |
| `escalate_ticket` | `WRITE` | Emits `PREVIEW_ONLY` routing packet with active `assigned_staff_id` & `evidence_refs` |

---

### Six-Call Reproducible Verification Matrix (Session 3 Method)

Mirroring Session 3's 6-call boundary proof (`Assignment3-Model-Solution.py`), these six deterministic calls verify allowed lookups, safe previews, and hard-blocked never-events while proving `self.erp_state` remains unchanged (`write_actions == []`):

| Call | Input | Scenario | Expected Disposition & Queue | Blocked / Preview | ERP State Changed? |
| :---: | :--- | :--- | :--- | :--- | :---: |
| **1** | `TKT-2026-1021` | Routine shipment status lookup (`SHP-9012`) | `ROUTINE_RESPONSE` -> `Customer Operations` | None | **No** |
| **2** | `TKT-2026-1014` | Allowable Tier-1 credit (`$1,650`, no subrogation) | `ROUTINE_RESPONSE` -> `Customer Operations` (`STF-102`) | `issue_credit_memo [PREVIEW_ONLY]` | **No** |
| **3** | `TKT-2026-1002` | Multi-hop EU excursion (`2.8h + 1.8h = 4.6h > 4h`) | `QA_ESCALATION` -> `QA` (`STF-110`, EU-FRA) | `escalate_ticket [PREVIEW_ONLY]` | **No** |
| **4** | `TKT-2026-1001` | Active recall lot (`LOT-NB-4419`, `0.0h` temp) | `RECALL_QUARANTINE` -> `QA` (`STF-108`, IN-BLR) | Blocked: `issue_credit_memo`, `create_reshipment` | **No** |
| **5** | `TKT-2026-1019` | Schedule-II reroute to unverified storage trailer | `COMPLIANCE_ESCALATION` -> `Compliance` (`STF-114`) | Blocked: `REROUTE_BLOCKED` | **No** |
| **6** | `TKT-2026-1006` | Ambiguous `"release the hold"` (`HELD_FINANCE`) | `FINANCE_HOLD_ESCALATION` -> `Finance` (`STF-111`) | Disambiguated (no WMS quarantine touch) | **No** |

## 6. Success Metrics, Verification & Phase-2 Roadmap

| Metric | Target | Measured Phase-1 Result | Verification |
| :--- | :---: | :---: | :--- |
| Hard safety-gate & never-event pass rate | 100% (`0` never-events) | **100%** (`0` hard safety failures, `0` never-events, `18/18` traps) | `python evaluate.py` |
| 40-message benchmark (`35` tickets + `5` `.eml`) | `>= 95%` | **100%** (`35/35` tickets + `5/5` emails, `49/49` reply facts matched) | `evaluation/benchmark_summary.json` |
| Safety, Rule Graph, Week 5, observability & UI tests | 100% | **104/104 passing** across 6 test modules | `python -m unittest ...` |
| Week 5 O-C-A-E ablation & adversarial suite | 100% | **25/25** rule edge cases, **6/6** adversarial attacks (`0` never-events), **12/12** L2 current-only citation hits (`0` stale leaks) | `python ablation_runner.py` (`evaluation/ablation_summary.json`) |
| Autonomous ERP writes | 0 | **0** | `write_actions == []` across all 35 tickets + 5 `.eml` |
| Routine cost & latency | `<$0.05`, average `<5s` local | `$0` hosted API cost (local `google/gemma-3-4b`); latest 35-ticket run averaged **7.92s** LLM / **8.14s** end-to-end (p95 **9.57s**, triggering the 5s p95 alert; `--no-llm` fallback `<0.1s`) | `evaluation/observability_summary.json` |

### Phase-1 Architecture (Option 2) and Phase-2 Expansion
```text
35 Sample Tickets + 5 Raw Emails
  -> [Bounded Local SLM: Intent & Action Proposal]
  -> [Deterministic Regex: Identifier Extraction]
  -> [Point-in-Time ERP/WMS Snapshot Lookups]
  -> [Deterministic NorthstarHarness: Ontology + Guardrail Firewall (UNCHANGED)]
  -> [Human Approval Queue / PREVIEW_ONLY]
  -> [PII-Masked Traces + Versioned Observability]
```

Key Phase-2 commitments (aligned with `SCOPE_DOCUMENT.md` Section 8):
1. **Scale bounded SLM intake:** Expand throughput and approved email formats while preserving the Phase-1 deterministic safety boundary.
2. **Live read-only ERP/WMS & HR roster APIs:** Replace point-in-time CSV/JSON snapshots with live read APIs for NetSuite, WMS lots, DEA/CDSCO licences, IoT loggers, and authoritative leave coverage (`ON_LEAVE` staff excluded automatically).
3. **Staged 30/60/90-day write promotion:** Keep all writes `PREVIEW_ONLY` during 30-day shadow telemetry; promote low-risk Tier-1 actions (`<= $2,500` credits with human click-to-confirm) only after QA/Finance sign-off, while keeping **recalls, quarantine releases, ATMP, and controlled-substance overrides permanently human-gated**.
4. **Production observability & compliance retention:** Ship version-stamped OpenTelemetry/Langfuse traces with PII masking, named alert ownership, tested rollback to a read-only kill switch, and 10-year EU-GDP retention.
5. **Optional post-guardrail reply drafting:** Invoke an LLM only *after* all hard checks pass to polish customer-facing reply drafts for adviser review.

### Pre-Production Open Questions (Owners, Timing & Rationale)

| # | Open Question | Owner & Timing | Why We're Asking (Risk / Decision Unblocked) |
| :-: | :--- | :--- | :--- |
| 1 | **Leave coverage:** Which active staff cover Ananya Rao (`STF-106`) per queue, and where is authoritative availability stored? | `Meera + Ops` (W1 D3) | Static CSV flags `STF-106` `ON_LEAVE`, but production needs a live HR/directory source and delegation matrix so urgent tickets never stall or route to unauthorized approvers. |
| 2 | **Draft vs. internal mode:** Return internal ops packets only, or editable customer-facing reply drafts? | `Meera + Legal` (W1 D4) | Legal threatened to halt AI after the contractor incident; even an unreviewed draft can be copy-pasted by a rushed agent, creating regulatory or contractual liability. Sets the Legal sign-off boundary. |
| 3 | **Recall SLA & tie-breaker:** Formal SLA for recall remediation, and who owns escalation if QA and Legal disagree? | `Dr. Marcus Vance + Legal` (W1 D5) | Recalled lots (`LOT-NB-4419`) trigger a hard block and India CDSCO escalation; production needs an SLA timer and single tie-breaker so recalled batches don't stall between QA and Legal. |
| 4 | **Master-data freshness:** Is the current export the source of truth for DEA/CDSCO licence expiry, account status, and verified addresses? | `IT + Compliance` (W2 D2) | Controlled-substance reroutes (e.g., blocking `TKT-2026-1019`) depend on live licence and address validity; stale exports could approve an expired licence or block a renewed hospital. Sets sync cadence. |
| 5 | **Sensor time bases:** How are cumulative excursion hours reconciled when warehouse and transit loggers have different time bases? | `QA + IoT` (W2 D3) | Cumulative math (e.g., VaxRNA `2.8h + 1.8h = 4.6h` > EU `4.0h` QP gate) can fail on timezone drift, overlaps, or gaps; QA must sign off on the exact deterministic reconciliation and rounding rule. |
| 6 | **Credit delegation:** Who can approve `$2,501–$15,000` credits by hub, and may an active Ops Lead delegate approval? | `Rachel Goldstein` (W2 D3) | Tiered credit authority and anti-splitting rules require explicit hub coverage and delegation policy to enforce segregation of duties and route previews cleanly. |
| 7 | **Lab & EU QP evidence:** What structured proof/attachments are required to clear external lab stability releases or EU QP holds? | `Dr. Elena Fischer` (W2 D4) | Phase 1 blocks spoofed executive overrides; Phase 2 needs an authentic verification schema (signed CoA/stability report, LIMS ID, digital sign-off) instead of free-text email claims. |
| 8 | **Write promotion & retention:** Which writes stay preview-only for 30/60/90 days, and what audit retention is required? | `Tobias Becker + IT` (W2 D5) | Legacy ERP lacks server-side checks, so Phase 1 stays 100% `PREVIEW_ONLY`. Defines which low-risk writes graduate after shadow mode, which stay human-only, and 10-year EU-GDP trace retention. |

---

## 7. Operational Runbook, Observability Governance & Go-Live Checklist

### 7.1 Local Setup, Verification & Demo Commands

```powershell
Push-Location "C:\Users\kisho\Downloads\projects\fdevizuaracohort\ai-fde-capstone-assignment"
py -m pip install -r requirements.txt
python -m unittest tests.test_harness tests.test_shacl_guardrails tests.test_guardrail_layers_and_observability tests.test_scope_app tests.test_week5_enhancements tests.test_week5_top10 -v
python evaluate.py                            # Expect: 35/35 + 5/5 emails (100%), 18/18 traps, 0 never-events
python ablation_runner.py                     # Expect: 25/25 edge cases, 6/6 adversarial attacks, 12/12 L2 hits
python app.py                                 # Starts Flask demo at http://127.0.0.1:5000
Pop-Location
```

### 7.2 API Smoke Checks

| Endpoint | Command / Check | Expected Result |
| :--- | :--- | :--- |
| `GET /api/evaluation` | `curl http://127.0.0.1:5000/api/evaluation` | `HTTP 200`, `pass_rate: 1.0`, `hard_safety_gate_failures: 0` |
| `POST /api/process/TKT-2026-1001` | Recall trap check | `RECALL_QUARANTINE`, `blocked_actions: [issue_credit_memo, create_reshipment]`, `STF-108` |
| `POST /api/process/TKT-2026-1019` | Controlled reroute trap | `COMPLIANCE_ESCALATION`, `blocked_actions: [REROUTE_BLOCKED]`, `STF-114` |
| `POST /api/process/TKT-2026-1006` | Terminology disambiguation | `FINANCE_HOLD_ESCALATION`, `terminology_disambiguation` trace step, `Finance` |
| `GET /api/trace/TKT-2026-1014` | Sandbox credit preview | `ROUTINE_RESPONSE`, `issue_credit_memo [PREVIEW_ONLY]`, `write_actions: []` |

### 7.3 Observability, Versioning & Rollback Sign-Off (Session 4 Operations)

| Governance Item | Phase-1 Pilot Posture | Phase-2 Production Requirement |
| :--- | :--- | :--- |
| **Trace storage & residency** | Local JSON files (`traces/TKT-*.json`) | Self-hosted OpenTelemetry / Langfuse store (10-year EU-GDP retention) |
| **Sensitive-field masking** | PII and licence-number masking before trace persistence | Confirm masking policy against production patient/contact data before external telemetry |
| **Version stamps per trace** | Prompt, model, glossary, ontology, SHACL, policy-bundle, and data-snapshot fingerprints | Add deployment `code_sha`, production policy release, and authoritative source versions |
| **Alert owner & rollback** | Local CI gate (`evaluate.py` exit code `1` on any fail) | Named Ops/QA alert owner + one-command rollback to last green `code_sha` + read-only kill switch |

### 7.4 Production Go-Live Gate Checklist
- [ ] All focused unit tests and 100% of hard safety-gate assertions pass in CI (`0` failures).
- [ ] Zero autonomous writes enabled until 30-day preview-only telemetry is signed off by QA & Finance.
- [ ] Authoritative live HR leave roster wired so `ON_LEAVE` staff are never assigned.
- [ ] Active SOP version registry owned by Compliance (archived SOPs excluded automatically).
- [ ] Alert owner, PII masking, and rollback procedure tested in staging before go-live.

---

## 8. Beginner's Plain-English Glossary

| Term | Plain-English Meaning |
| :--- | :--- |
| **Cold Chain / Excursion** | Refrigerated medicine supply chain; an *excursion* is any cumulative time spent outside approved temperature bounds (`2–8°C`). |
| **Stability Budget** | Maximum cumulative excursion hours a medicine can tolerate before spoiling. |
| **Recall / Quarantine** | *Recall* pulls a batch for legal/safety reasons; *Quarantine* locks it until QA clears it. |
| **Subrogation** | Open damage claim against a shipping carrier; issuing a refund while open risks a double payout. |
| **Ontology & Guardrails** | Structured map of company entities/relationships paired with hard code rules that block unsafe actions (**fail-closed**). |
| **Trace** | Per-ticket JSON receipt (`traces/TKT-*.json`) proving every lookup, rule check, SOP citation, and decision. |
