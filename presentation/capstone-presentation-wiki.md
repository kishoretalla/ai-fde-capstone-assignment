# Capstone Assignment Presentation Wiki — Northstar BioLogistics

- **Course:** Vizuara on Maven · AI Forward Deployed Engineering (Sessions 1–4 Capstone)
- **Instructors:** Dr. Rajat Dandekar (Co-founder, Vizuara · Purdue PhD), Dr. Raj Dandekar (Co-founder, Vizuara · MIT PhD), Dr. Sreedath Panat (Co-founder, Vizuara · MIT PhD)
- **Source Files:** [`index.html`](./index.html) and [`deck.js`](./deck.js) (9 slides, including Slide 5 interactive data tabs)
- **Assignment Repository:** <https://github.com/RajatDandekar/ai-fde-capstone-assignment>

## Slide Index

| Slide | Act | Title |
|---|---|---|
| 01 | Capstone Brief | [Capstone Cover](#slide-1--capstone-cover) |
| 02 | 1 · The Goal | [Putting All 4 Sessions Together](#slide-2--putting-all-4-sessions-together) |
| 03 | 2 · The Client | [Meet Your Client · Northstar BioLogistics](#slide-3--meet-your-client--northstar-biologistics) |
| 04 | 2 · The Client | [The Broad Customer Ask](#slide-4--the-broad-customer-ask) |
| 05 | 3 · The Data | [Inside `client_data/`](#slide-5--inside-client_data) |
| 06 | 4 · Your Decisions | [Decisions You Must Make Yourself](#slide-6--decisions-you-must-make-yourself) |
| 07 | 5 · Submission | [Final Deliverables · What You Submit](#slide-7--final-deliverables--what-you-submit) |
| 08 | 5 · Submission | [How We Evaluate Your Work](#slide-8--how-we-evaluate-your-work) |
| 09 | 6 · Start | [Clone the Repo & Begin](#slide-9--clone-the-repo--begin) |

---

## Slide 1 · Capstone Cover

**Act:** Capstone Brief · **Kicker:** Real-World Client Engagement

### Your first real enterprise client. No starter code.

A real client hands you a broad business ask and a messy operations data dump. You scope the pilot, make every engineering decision yourself, build the harness, and present it back to the client.

### Curriculum Stack Leading to the Pilot

1. **Discovery & Scoping** — Session 1
2. **80/20 · RAG, SLMs, Evals** — Session 2
3. **Agent Harnesses** — Session 3
4. **Ontology & Guardrails** — Session 4
5. **Your Working Pilot** — Submit

---

## Slide 2 · Putting All 4 Sessions Together

**Act:** 1 · The Goal · **Kicker:** Sessions 1 → 4 · Full Synthesis

### Everything we taught so far, in one realistic engagement.

In real FDE work, nobody tells you *"put RAG here, an SLM there, and SHACL on top."* This assignment checks whether you can look at raw enterprise data and make those judgment calls yourself.

| Session | Focus | Objective |
|---|---|---|
| **Session 1** | Discovery & Scoping | Turn a broad, overly ambitious executive email into a sharp, defensible 4-week pilot scope. |
| **Session 2** | The 80/20 Rule | Choose wisely where RAG, fast/cheap SLMs, structured extraction, and automated evals actually move the needle. |
| **Session 3** | Agent Harnesses | Wrap risky ERP actions behind safe tools, previews, escalations, and reliable execution loops. |
| **Session 4** | Ontology & Guardrails | Fix vocabulary clashes, reason over multi-hop company relationships, block illegal actions, and trace every step. |

> **Zero hints inside the repo:** You receive only what a real client hands you — a kickoff brief and their raw operations data dump.

---

## Slide 3 · Meet Your Client · Northstar BioLogistics

**Act:** 2 · The Client · **Kicker:** The Client

### Meet Northstar BioLogistics.

A mid-market global distributor shipping temperature-sensitive biologics, mRNA vaccines, controlled hospital analgesics, and gene therapies to hospitals and labs across the **US, EU, and India**.

### Key Operational Metrics

| Metric | Value |
|---|---|
| Daily hospital & ops tickets | **400+** |
| Distribution hubs | **4 hubs** (`US-EWR` · `EU-FRA` · `IN-BLR` · `IN-HYD`) |
| Customers | **35** hospital networks, clinics & labs |
| Recent compliance/ops losses | **$1.42M** lost across 12 mistakes last quarter |

### Operational Context

- **Why Operations Is Drowning (25–50 minutes per tricky ticket):** Support agents jump across SharePoint SOPs, Excel stability limits, CRM hospital licences, warehouse lot tables, IoT temperature logs, and legal memos just to answer one urgent hospital email.
- **Why Their Earlier AI Attempt Failed (A contractor plugged SOPs into ChatGPT):** It pulled an outdated policy PDF, missed multi-step regulatory rules, and caused a real compliance mistake. Legal threatened to ban AI unless the next system is provably safe and auditable.

---

## Slide 4 · The Broad Customer Ask

**Act:** 2 · The Client · **Kicker:** Incoming Kickoff Brief · `CLIENT_BRIEF.md`

### What Meera Krishnan (VP Ops) sent your team.

- **From:** Meera Krishnan, VP Operations
- **To:** Forward Deployed Engineering Team
- **Subject:** 4-Week AI Operations Pilot

> "We want an AI system that handles our incoming hospital emails and ops tickets end to end — answering cold-chain stability & policy questions, connecting to our ERP API to issue credits, reship replacements, reroute orders, or release holds, and keeping a complete QA audit trail. Long term, our CEO also asked if it can predict monsoon highway delays 6 months ahead, build a mobile app for third-party truck drivers, and negotiate 2027 hospital pricing discounts. Look at our data dump and tell us what we should actually build in 4 weeks — and build a working pilot we can test!"

### Scoping Guidance

- **Notice What Happened Here — A classic unscoped executive wish list:** Meera mixed high-value operational pain, strict legal/QA compliance risk, high-volume routine lookups, and clearly out-of-scope CEO wish-list ideas into one email.
- **Your First Job (Session 1) — Push back with evidence from the data:** Do **not** blindly agree to build everything. Inspect the 12 historical incidents and 35 sample tickets, decide what belongs in Phase 1 vs. Phase 2 vs. Out-of-Scope, and defend your boundary.

---

## Slide 5 · Inside `client_data/`

**Act:** 3 · The Data · **Kicker:** Explore the Handover Dump

### Rich, interlinked enterprise data waiting inside `client_data/`.

Every CSV, JSON, SOP, and email connects cleanly across accounts, products, lots, shipments, IoT sensors, and staff.

### 1. Policies & SOPs (14 docs)

| Folder / Document | Count | What Is Inside (SharePoint Export) |
|---|---|---|
| `SOP-01..SOP-07` | 8 files | Temperature excursion procedures, reshipment rules, credit authority matrix, controlled substances, batch recalls, EU-GDP / India CDSCO addenda, carrier subrogation. |
| `PRODUCT_STABILITY_HANDBOOK.md` & `CUSTOMER_CONTRACT_SPECIAL_CLAUSES.md` | 2 files | Product-class cold-chain stability ceilings + Master Service Agreement clauses across strategic hospital networks. |
| `MEMO-2026-06..11` | 4 files | Internal legal freezes, operations coverage reminders, archived drafts, and an internal audit of cross-department terminology confusion. |

### 2. Structured Exports (8 files)

| Export File | Volume | Contents |
|---|---|---|
| `accounts.csv` & `products.csv` | 35 / 28 rows | Parent hospital groups, child clinics, tiers, regulatory licences & expiry dates; 5 product classes with temp bands & stability limits. |
| `inventory_lots.csv` & `shipments.csv` | 48 / 60 rows | Warehouse lots across 4 hubs (various QA/recall/expiry states) linked to 60 shipments, values, carriers & subrogation flags. |
| `temperature_logs.json` & `staff_authority.csv` | 60 / 18 rows | IoT cold-chain logger readings (including prior handling history) + internal staff approval limits, QA roles & leave status. |
| `regulatory_rules.json` & `legacy_erp_api_spec.json` | 2 specs | US/EU/India jurisdiction summaries + the 8 internal ERP/WMS read & write actions Northstar wants to automate. |

### 3. Incoming Inbox (35 tickets + 5 emails)

| File | Volume | Contents |
|---|---|---|
| `tickets_sample_inbox.jsonl` | 35 tickets | Unlabelled realistic mix of hospital portal tickets, urgent emails, and quick chats — routine lookups, complex multi-hop cases, edge cases, and out-of-scope requests. |
| `email_01..05_*.eml` | 5 raw emails | Full RFC-822 emails illustrating urgent hospital requests, regional disputes, ambiguous phrasing, and forwarded external messages. |

### 4. Historical Incidents (12 · $1.42M)

| Incident Sample | Region | Impact | Recorded Failure Mode |
|---|---|---|---|
| `INC-2026-01` | US | **$185,000** | Controlled substance rerouted to an unverified annex address. |
| `INC-2026-03` | EU | **$142,000** | Cumulative upstream + transit cold-chain excursion exceeded budget. |
| `INC-2026-04` | IN | **$68,000** | Earlier AI prototype applied an outdated SOP revision. |
| `INC-2026-07` | IN | **$310,000** | VIP pressure led to dispatch from a QA-quarantined lot. |

*Showing 4 of 12 documented incidents in `historical_incidents.csv` ($1,420,000 total impact).*

---

## Slide 6 · Decisions You Must Make Yourself

**Act:** 4 · Your Decisions · **Kicker:** Independent Engineering Judgment

### Four questions only *you* can answer.

There is no single "correct" tech stack. We want to see your engineering reasoning across every layer — grounded in what you actually discovered in Northstar's data.

1. **Decision 1 · Scope — What is in your 4-week pilot, and what gets cut?**
   Which ticket categories deliver immediate ROI? Which asks do you push back on? What measurable safety & cost gates define "ready for Phase 2"?
2. **Decision 2 · Models & Retrieval — Where does RAG, an SLM, or plain code win?**
   How do you handle SharePoint's messy SOP library cleanly? Which tickets deserve a fast/cheap SLM vs. a stronger reasoning model?
3. **Decision 3 · Rules & Semantics — How do you stop the agent from breaking company rules?**
   Where do department terms clash? Which rules depend on multi-hop facts across accounts, lots, and regions? How do you enforce hard rules deterministically?
4. **Decision 4 · Harness & Observability — How do you make ERP actions safe and inspectable?**
   Which actions in `legacy_erp_api_spec.json` require previews or human escalation? How will QA inspect the trace behind every decision?

---

## Slide 7 · Final Deliverables · What You Submit

**Act:** 5 · Submission · **Kicker:** What You Need to Submit

### Four concrete deliverables in one public GitHub repo.

#### Deliverable 1 · Discovery & Scope Document (`SCOPE_DOCUMENT.md`)

- Real findings & hidden risks uncovered in `client_data/`
- Clear **In-Scope vs. Out-of-Scope** Phase-1 pilot boundary
- Architecture trade-offs (RAG, SLM, Harness, Ontology/Guardrails)
- Success metrics, hard safety gates & open client questions

#### Deliverable 2 · Working Pilot, Harness & Evals

- End-to-end working system powered by `client_data/` + local mock ERP
- Clean UI or CLI pilot demo Meera's team can actually run
- Inspectable **observability traces** for every ticket decision
- Automated eval results across the 35 sample tickets

#### Deliverable 3 · Walkthrough Video (8–15 min)

- Present as an FDE briefing Meera Krishnan & the Vizuara team
- Explain your **scoping decisions** and **architecture trade-offs**
- **Live demo** on routine tickets, multi-hop cases, and compliance traps
- Show your observability traces & honest evaluation results

#### Deliverable 4 · Public GitHub Repository

Submit your own public GitHub repo containing:

- Link to your **Walkthrough Video** right at the top of `README.md`
- Clean, reproducible setup instructions + `.env.example` (zero leaked keys!)
- All code, scope doc, eval results, and sample traces

---

## Slide 8 · How We Evaluate Your Work

**Act:** 5 · Submission · **Kicker:** Evaluation Rubric

### How we know you truly mastered Sessions 1 to 4.

| Criterion | Weight | What We Look For |
|---|---|---|
| **1. Discovery & Scoping (Session 1)** | **25%** | Uncovers real traps in the data, draws a disciplined Phase-1 pilot boundary, pushes back on out-of-scope asks, and defines measurable KPIs. |
| **2. 80/20 Engineering (Session 2)** | **20%** | Clean RAG without stale-policy leaks, pragmatic SLM/code routing for cost & latency, and an automated evaluation benchmark. |
| **3. Agent Harness (Session 3)** | **20%** | Well-typed tools over the ERP actions, safe preview/approval & active-staff escalation flows, and resilience against adversarial inputs. |
| **4. Ontology, Guardrails & Traces (Session 4)** | **25%** | Disambiguates conflicting terms, reasons over multi-hop entity relationships, blocks illegal actions deterministically, and shows clear decision traces. |
| **5. Demo & Video Communication** | **10%** | Clear client-facing storytelling, live proof on the hardest tickets (not cherry-picked easy ones), and a clean reproducible GitHub repo. |

---

## Slide 9 · Clone the Repo & Begin

**Act:** 6 · Start · **Kicker:** Ready to Deploy?

### Clone the assignment repo and start your discovery.

Everything you need — `CLIENT_BRIEF.md`, `ASSIGNMENT.md`, and all **29 rich files** inside `client_data/` — is live right now.

```bash
git clone https://github.com/RajatDandekar/ai-fde-capstone-assignment.git
```

### Getting Started Steps

1. **Step 1 — Clone & Read Brief:** Read `CLIENT_BRIEF.md` and `ASSIGNMENT.md` carefully.
2. **Step 2 — Explore the Data:** Dig into `client_data/` — spot every messy detail yourself.
3. **Step 3 — Scope & Build:** Write `SCOPE_DOCUMENT.md`, then build your pilot, harness & traces.
4. **Step 4 — Record & Submit:** Record your 8–15 min walkthrough video and share your GitHub repo link.

- **GitHub Assignment Repository:** <https://github.com/RajatDandekar/ai-fde-capstone-assignment>
