# Northstar BioLogistics — AI Operations Pilot

**Walkthrough video:** *Add the 8–15 minute Loom/YouTube/Google Drive link here before submission.*

## Deliverables

- [Discovery and scope](./SCOPE_DOCUMENT.md)
- [35-ticket evaluation](./evaluation/benchmark_summary.json)
- [Benchmark detail](./evaluation/benchmark.csv)
- [Customer demo](http://127.0.0.1:5000)
- [Trace logs](./traces)

## What is built

This pilot turns the Northstar sample inbox into grounded, auditable operational decisions. It loads all 35 tickets and local ERP/WMS-style exports, applies current SOPs and deterministic regulatory rules, blocks unsafe actions, previews every write, and produces inspectable traces.

## Run locally

```powershell
py -m pip install -r requirements.txt
python evaluate.py
python app.py
```

Open `http://127.0.0.1:5000`.

## Run tests

```powershell
python -m unittest tests/test_harness.py
python evaluate.py
```

## Architecture

```text
35 tickets + local exports
        -> Ticket/entity retrieval
        -> Deterministic excursion & policy engine
        -> Hard guardrails -> block / escalation
        -> Read-only response + approval preview
        -> JSON trace + benchmark
```

The pilot avoids a paid model dependency. Structured extraction and policy decisions are deterministic, making safety behavior reproducible and approximately $0 per ticket for this data set.

## Repository map

| Path | Purpose |
|---|---|
| `SCOPE_DOCUMENT.md` | Discovery, scope, trade-offs, metrics, and open questions |
| `northstar_harness.py` | Local harness and policy engine |
| `app.py` | Flask demo surface |
| `evaluate.py` | 35-ticket benchmark |
| `tests/test_harness.py` | Focused safety unit tests |
| `traces/` | Per-ticket inspectable traces |
| `evaluation/` | Benchmark table and summary |
| `client_data/` | Client brief and source exports |

## Security and setup

Copy `.env.example` to `.env` only if you later add a model provider. Never commit `.env` or API keys. The local pilot has no write execution path: every write remains blocked or returned as a human approval preview.
