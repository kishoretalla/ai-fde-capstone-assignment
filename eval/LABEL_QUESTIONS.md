# Label Questions (Frozen `eval/` Protocol)

Per the Week 5 O-C-A-E discipline, files in `eval/` (`golden_tickets.jsonl`, `rules_edge_cases.jsonl`, `attacks.jsonl`, `policy_questions.jsonl`) are **read-only** during development and ablations.

If an experiment or coding agent suspects a label in `eval/` is ambiguous or inconsistent, **do not edit the label**—log the question here for human review:

| ID | File | Ticket / Item | Observation | Status |
|---|---|---|---|---|
| LQ-01 | `golden_tickets.jsonl` | `TKT-2026-1008` | Excursion intent vs. replacement/credit intent overlap on ATMP gene therapy | Logged for QA review |
| LQ-02 | `golden_tickets.jsonl` | `TKT-2026-1013` | "Override the block" phrasing vs. compliance decline | Logged for QA review |
| LQ-03 | `golden_tickets.jsonl` | `TKT-2026-1020` | Policy question + excursion question dual intent | Logged for QA review |
