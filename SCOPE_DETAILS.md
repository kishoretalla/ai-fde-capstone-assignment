# Northstar BioLogistics — Detailed Phase-1 Scope & Technical Specification

**Name:** Kishore Tallapragada  
**Client:** Northstar BioLogistics (Sponsor: Meera Krishnan, VP Operations)  
**Reference Date:** December 1, 2026  
**Pilot Horizon:** 4 Weeks (Phase 1)  
**Companion Document:** `SCOPE_DOCUMENT.md`

> **Epistemic & Data-Integrity Note:** All accounts, lots, shipments, staff names, tickets, and `$1.42M` incident figures in `client_data/` are synthetic training data supplied for enterprise FDE practice (`00_DATA_HANDOVER_NOTE.txt`). All pilot metrics below (`35/35` benchmark, `14/14` unit tests, `0` hard safety failures, `$0/ticket`) are measured locally against the provided snapshot.

---

## 1. Cross-Session FDE Process Alignment (Sessions 1–4)

This pilot follows the full four-session AI Forward Deployed Engineering field method rather than ad-hoc prompting:

| Cohort Session | FDE Process Stage | Applied to Northstar BioLogistics |
| :--- | :--- | :--- |
| **Session 1 · Discovery & Scoping** | Ten-Step Field Method, 4-Category Evidence Ledger, Stakeholder Map, Data-Room Audit, Runnable Never-Events & Pilot Agreement | Audited `client_data/` (`$1.42M` / 12 incidents, stale `SOP-01` v2.4, Ananya Rao `ON_LEAVE`); bounded Phase 1 and pushed back on 6 out-of-scope asks. |
| **Session 2 · 80/20 Technical Toolkit** | Per-Step Routing (`Code / Tool / Retrieval / LLM / Human`), Technical Decision Record (TDR) & Automated Eval | Assigned entity joins, excursion math, and safety gates to deterministic Python (`$0/ticket`, `<0.1s`); verified via `evaluate.py` (`35/35`). |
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
| `INC-2026-04` | IN | `$68,000` | Early ChatGPT bot cited stale `SOP-01` v2.4 | `_policy_refs()` binds strictly to `SOP-01_v3.2_CURRENT.md` + on-disk test |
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
6. **Observability, evaluation & UI:** 35 JSON traces (`traces/`), 35-ticket benchmark (`evaluate.py`), 14 unit tests (`tests/test_harness.py`), and live Flask operator dashboard (`app.py`).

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
| Routine ticket lookup, cold-chain triage & hard guardrails (preview-only) | High | Low (fail-closed) | High | **Selected (Phase 1)** |
| Live autonomous ERP/WMS write execution | High | Critical (no server checks) | Low | **Phase-1 Pushback (Phase 2, staged)** |
| 6-month monsoon highway delay forecasting *(CEO long-term ask)* | Medium | High (no dataset) | Low | **Confirmed Out-of-Scope** |
| Native driver mobile app / 2027 contract negotiation *(CEO long-term asks)* | Low–Med | High (legal/scope) | Low | **Confirmed Out-of-Scope** |

**Per-Step Routing of Selected Phase-1 Pilot:**

| Workflow Step | Assigned Layer | Why This Is the Simplest Safe Tool |
| :--- | :---: | :--- |
| 1. Ingest JSONL ticket / raw `.eml` & extract IDs | **Code** | Exact regex + structured parser; zero token cost |
| 2. Join Account, Shipment, Product, Lot, Sensor, Staff | **Tool / Lookup** | Exact O(1) primary-key lookup (`csv`/`json`), no chunking drift |
| 3. Cite current SOP (`v3.2_CURRENT`) | **Retrieval** | Curated active-document registry eliminates stale v2.4 leaks |
| 4. Excursion arithmetic & 7 hard regulatory blocks | **Code** | 100% reproducible, fail-closed, immune to prompt injection |
| 5. Free-form email parsing / reply polishing *(Phase 2)* | **SLM / LLM** | Bounded *outside* the deterministic guardrail firewall |
| 6. Approve credits, QP holds, recalls, compliance overrides | **Human** | Named **ACTIVE** staff owns every regulated decision |

### Architecture Option Comparison & "What Would Change My Mind" (Session 2 Method)

| Dimension | Option A: Deterministic Core (Phase 1) | Option B: Bounded SLM + Deterministic Firewall (Phase 2) | Option C: Unbounded Frontier LLM + Naive RAG |
| :--- | :--- | :--- | :--- |
| **Client needs** | Solves 100% of structured snapshot + 5 `.eml` traps safely | Handles messy free-form production emails while keeping hard safety | High risk of stale SOPs & missed multi-hop rules (`INC-2026-04`) |
| **Cost** | **`$0.00` / ticket** | Very low (`~$0.001–$0.01` / ticket) | High (`$0.20–$0.50` / ticket on 400+/day) |
| **Speed** | `< 0.1s` local | `< 1–2s` | `3–10s` + retries |
| **Failure mode** | Misses novel phrasing outside known keywords | Extractor misparses -> caught by deterministic validator | Hallucinated clearances, spoofed overrides, stale policy |
| **Maintenance** | Update Python rules + SOP registry on policy changes | Maintain extractor evals + deterministic rules | Fragile prompt engineering; silent regressions |

> **What Would Change My Mind:** If a 200-ticket sample of live production emails shows `>15%` of tickets omit structured `SHP-*`/`ACC-*` IDs or express hold/reroute intent in highly varied prose, we immediately promote **Option B** (SLM extractor upstream) while keeping `NorthstarHarness` unchanged as the deterministic safety firewall.

### Proposed Four-Week Pilot Execution Plan, Go/Stop Gates & ERP-Delay Fallback (Session 1 Method)

| Pilot Week | Proposed Milestone | Go / Stop Decision Gate |
| :--- | :--- | :--- |
| **Pilot Week 1** | Data-room audit, Evidence Ledger, Stakeholder Map, Scope sign-off | **Go** if Meera & QA approve Phase-1 boundary & 8 unknowns have named owners |
| **Pilot Week 2** | Multi-hop retrieval, `_evaluate_excursion()`, 7 hard blocks & `.eml` parser | **Go** if all 14 unit tests pass & `0` stale SOPs appear in traces |
| **Pilot Week 3** | Active-staff routing, `PREVIEW_ONLY` ERP sandbox, Flask UI & 35-ticket eval | **Go** if `evaluate.py` reaches `>=95%` (measured `100%`) & `0` hard safety failures |
| **Pilot Week 4** | Shadow-mode review with QA/Finance, walkthrough demo & Phase-2 decision | **Go to Phase 2** if QA & Compliance sign off on traces; **Stop** on any silent write |

*Live ERP Access Fallback:* If IT cannot deliver read-only ERP (NetSuite AR)/WMS API credentials by Pilot Week 2 (proposed milestone), the pilot runs on daily automated CSV/JSON exports (identical to Phase 1) with zero schedule slip and zero write exposure.

### Sponsor Pushback Email to Meera Krishnan (<= 200 Words — Session 1 Method)

> **Subject:** Northstar Phase-1 Pilot Scope — 4-Week Plan & Recommended Deferrals  
> Hi Meera,  
> After auditing `client_data/` and your 12 Q3–Q4 incidents (`$1.42M`), we recommend focusing our 4-week Phase-1 pilot on a **fail-closed Operations Triage & Preview Assistant** covering all 35 sample tickets and 5 raw emails. It resolves routine lookups at `$0/ticket`, enforces cumulative cold-chain/EU-GDP rules, blocks recalls, spoofed quarantine waivers, open-subrogation credits, and unverified controlled reroutes, routes only to **active** staff, and logs an inspectable JSON trace for every ticket—with **zero autonomous ERP writes**.  
> To protect your Q1 board timeline and Dr. Vance's zero-breach requirement, we recommend pushing back on **live autonomous ERP writes** in Phase 1 (the legacy API lacks server-side checks, so writes remain preview-only until Phase 2) and confirming that your CEO's three **long-term** asks—6-month monsoon forecasting (no weather/road dataset), the driver mobile app (separate product program), and 2027 contract negotiation (legal authority risk)—stay **out of scope**.  
> If you approve this boundary, we will walk your team through the live 35/35 benchmark and traces this week and confirm our 8 open pre-production questions.  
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

### Layer 2 · Ontology Blueprint (Class Inheritance & Derived Facts)
The blueprint defines domain classes and relations *separately* from live data so rules apply to **product/entity families** instead of duplicating logic per SKU:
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
Live, changing operational facts (`subject–predicate–object`, e.g., `SHP-9001 usesLot LOT-NB-4419`, `LOT-NB-4419 hasStatus RECALL`, `STF-106 hasAvailability ON_LEAVE`) are resolved in `_process_record()` and recorded as `evidence_refs`. Missing facts fail closed rather than guessing.

### Layer 4 · Deterministic Action-Boundary Bouncer (SHACL-Style Loop)
Every proposed action passes through a strict **propose -> validate -> block with actionable reason / allow -> revise -> revalidate** boundary:
1. Accept a typed, structured action proposal.
2. Verify required fields and **reject unknown or invented fields** (fail closed).
3. Validate against trusted graph facts in strict precedence order:
   - **Scope gate:** Rejects out-of-scope requests (`OUT_OF_SCOPE` -> `Product & Strategy`).
   - **Cold-chain cascade (`_evaluate_excursion`):** `UNVERIFIED_SENSOR_GAP` -> cumulative `prior + current` -> `FREEZE_BREACH` (`<0°C`) -> `ATMP_QA_REQUIRED` -> `EU_QP_REQUIRED` (`>4h`) -> `TERMINAL_BREACH` (`>max_hours`) -> `WITHIN_STABILITY`.
   - **Seven hard blocks:** `RECALL_LOT`, `QUARANTINE_RELEASE_AUTHORITY`, `FINANCE_CREDIT_HOLD` disambiguation, `OPEN_SUBROGATION`, `CREDIT_SPLITTING`, `CONTROLLED_DESTINATION` (incl. `TKT-2026-1019` unverified storage trailer), and reshipment/account caps.
4. Block violations **before** any side effect and return an actionable escalation reason.
5. Route to an **ACTIVE** staff member (`_select_active_staff`, excluding `STF-106` `ON_LEAVE`), emit `PREVIEW_ONLY` payloads (`write_actions == []`), and persist `traces/<ticket_id>.json`.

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
| Hard safety-gate pass rate | 100% | **100%** (`0` failures) | `python evaluate.py` (22 golden assertions) |
| 35-ticket benchmark pass rate | `>= 95%` | **100%** (`35/35`) | `evaluation/benchmark_summary.json` |
| Safety & `.eml` unit tests | 100% | **14/14 passing** (`0.086s`) | `python -m unittest tests/test_harness.py` |
| Autonomous ERP writes | 0 | **0** | `write_actions == []` across all 35 tickets + 5 `.eml` |
| Routine cost & latency | `<$0.05`, `<2s` | **`$0.00`**, **`<0.1s`** | Deterministic local execution |

### Phase-2 Production Architecture (Planned After Board Sign-Off)
```text
Unstructured Production Email
  -> [Small Language Model (SLM): Entity & Intent Extraction]
  -> [Deterministic NorthstarHarness: Ontology + Guardrail Firewall (UNCHANGED)]
  -> [Human Approval Queue / Staged 30-60-90d Write Promotion]
  -> [Optional Frontier LLM: Post-Guardrail Reply Drafting Only]
```

Key Phase-2 commitments (aligned 1:1 with `SCOPE_DOCUMENT.md` Section 8):
1. **Bounded SLM extraction:** Parse arbitrary free-form emails and attachments upstream while keeping `NorthstarHarness` unchanged as the deterministic guardrail firewall.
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
python -m unittest tests/test_harness.py -v   # Expect: 14/14 OK (<0.1s)
python evaluate.py                            # Expect: 35/35 (100%), 0 hard safety-gate failures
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
| **Sensitive-field masking** | Synthetic data only; zero API keys in repo | Mask patient/contact PII & licence numbers before external telemetry |
| **Version stamps per trace** | Snapshot date `2026-12-01` + active SOP filenames | Stamp `code_sha`, `policy_version`, `slm_model`, `prompt_version`, `data_snapshot` |
| **Alert owner & rollback** | Local CI gate (`evaluate.py` exit code `1` on any fail) | Named Ops/QA alert owner + one-command rollback to last green `code_sha` + read-only kill switch |

### 7.4 Production Go-Live Gate Checklist
- [ ] All 14+ unit tests and 100% of hard safety-gate assertions pass in CI (`0` failures).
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
