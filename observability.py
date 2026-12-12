"""Observability layer aligned with Session 4 (Guardrails and Observability).

Provides:
- OpenTelemetry-style Trace & Span recording (harness + 4 guardrail layers + system)
- Version manifest fingerprinting (prompt, model, glossary, ontology, SHACL, SOPs, ERP exports)
- PII / sensitive data masking before trace persistence or telemetry export
- Trace aggregation, SLA/safety alerting, named alert owner, and rollback playbook
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from ticket_understanding import SYSTEM_PROMPT


HARNESS_VERSION = "2.0.0"

ALERT_POLICY = {
    "owner": {
        "name": "Meera Krishnan",
        "role": "VP Operations (Named Pilot Alert Owner)",
        "escalation_channel": "#northstar-ai-ops-alerts",
    },
    "thresholds": {
        "max_error_rate": 0.02,
        "max_p95_latency_ms": 5000.0,
        "max_unexpected_write_actions": 0,
    },
    "rollback_playbook": (
        "1. Flip LLM_ENABLED=false to enforce deterministic-only safe mode. "
        "2. Pin northstar_glossary.ttl, northstar_ontology.ttl, and action_shapes.ttl "
        "to the last known-good version manifest tag. "
        "3. Re-run `python -m unittest tests.test_harness tests.test_shacl_guardrails "
        "tests.test_guardrail_layers_and_observability` and `python evaluate.py --no-llm`."
    ),
}

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
LICENCE_RE = re.compile(r"\b(?:US-DEA|EU-GDP|IN-CDSCO)-[A-Z0-9-]+\b")
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\w)")
SENSITIVE_KEYS = frozenset({
    "verified_ship_to_address",
    "regulatory_licence_id",
    "email",
    "phone",
    "address",
})


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()[:12]


def _sha256_file(path):
    file_path = Path(path)
    if not file_path.is_file():
        return "missing"
    return _sha256_bytes(file_path.read_bytes())


def _sha256_directory(directory):
    folder = Path(directory)
    if not folder.is_dir():
        return "missing"
    hasher = hashlib.sha256()
    for path in sorted(p for p in folder.iterdir() if p.is_file()):
        hasher.update(path.name.encode("utf-8"))
        hasher.update(path.read_bytes())
    return hasher.hexdigest()[:12]


def mask_pii(value):
    """Recursively mask emails, phone numbers, and regulatory licence IDs for telemetry."""
    if isinstance(value, str):
        masked = EMAIL_RE.sub("[MASKED_EMAIL]", value)
        masked = LICENCE_RE.sub("[MASKED_LICENCE_ID]", masked)
        masked = PHONE_RE.sub("[MASKED_PHONE]", masked)
        return masked
    if isinstance(value, list):
        return [mask_pii(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in SENSITIVE_KEYS and item:
                result[key] = f"[MASKED_{key.upper()}]"
            elif key == "sender" and isinstance(item, str):
                result[key] = mask_pii(item)
            else:
                result[key] = mask_pii(item)
        return result
    return value


def configured_telemetry_sinks():
    """Report which observability backends are configured via environment variables."""
    return {
        "local_json": {"enabled": True, "destination": "traces/<ticket_id>.json"},
        "opentelemetry_otlp": {
            "enabled": bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")),
            "env_var": "OTEL_EXPORTER_OTLP_ENDPOINT",
        },
        "langsmith": {
            "enabled": bool(os.environ.get("LANGSMITH_API_KEY")),
            "env_var": "LANGSMITH_API_KEY",
        },
        "langfuse": {
            "enabled": bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")),
            "env_var": "LANGFUSE_PUBLIC_KEY",
        },
        "sentry": {
            "enabled": bool(os.environ.get("SENTRY_DSN")),
            "env_var": "SENTRY_DSN",
        },
    }


def build_version_manifest(
    data_dir,
    *,
    base_dir=None,
    llm_provider="disabled",
    llm_model="rule-based-fallback",
    glossary_version="1.0",
    ontology_version="1.0",
):
    """Build the version manifest recorded on every trace (Session 4 Slide 49-51)."""
    root = Path(base_dir) if base_dir else Path(__file__).resolve().parent
    data_path = Path(data_dir)
    return {
        "harness_version": HARNESS_VERSION,
        "prompt_version": _sha256_bytes(SYSTEM_PROMPT.encode("utf-8")),
        "llm_provider": llm_provider,
        "llm_model": llm_model,
        "glossary_version": f"{glossary_version}@{_sha256_file(root / 'northstar_glossary.ttl')}",
        "ontology_version": f"{ontology_version}@{_sha256_file(root / 'northstar_ontology.ttl')}",
        "shacl_shapes_version": _sha256_file(root / "action_shapes.ttl"),
        "policy_bundle_version": _sha256_directory(data_path / "policies_and_sops"),
        "data_snapshot_version": _sha256_directory(data_path / "structured_exports"),
    }


class TraceRecorder:
    """OpenTelemetry-aligned trace & span recorder for a single ticket request."""

    def __init__(self, trace_id, ticket_id, versions):
        self.trace_id = trace_id
        self.ticket_id = ticket_id
        self.root_span_id = uuid.uuid4().hex[:16]
        self.versions = dict(versions)
        self.started_at = _utc_now_iso()
        self._start_perf = time.perf_counter()
        self.spans = []

    @contextmanager
    def span(self, name, layer="harness", attributes=None):
        span_id = uuid.uuid4().hex[:16]
        started_at = _utc_now_iso()
        start = time.perf_counter()
        record = {
            "span_id": span_id,
            "parent_span_id": self.root_span_id,
            "name": name,
            "layer": layer,
            "started_at": started_at,
            "ended_at": None,
            "duration_ms": 0.0,
            "status": "OK",
            "attributes": mask_pii(dict(attributes or {})),
        }
        try:
            yield record
        except Exception as exc:
            record["status"] = "ERROR"
            record["attributes"]["error_type"] = type(exc).__name__
            record["attributes"]["error_message"] = mask_pii(str(exc))
            raise
        finally:
            record["ended_at"] = _utc_now_iso()
            record["duration_ms"] = round((time.perf_counter() - start) * 1000.0, 2)
            record["attributes"] = mask_pii(record["attributes"])
            self.spans.append(record)

    def finish(self, status="COMPLETED"):
        return {
            "schema": "opentelemetry-compatible-v1",
            "trace_id": self.trace_id,
            "root_span_id": self.root_span_id,
            "ticket_id": self.ticket_id,
            "started_at": self.started_at,
            "ended_at": _utc_now_iso(),
            "total_duration_ms": round((time.perf_counter() - self._start_perf) * 1000.0, 2),
            "status": status,
            "pii_masking_applied": True,
            "versions": self.versions,
            "telemetry_sinks": configured_telemetry_sinks(),
            "spans": self.spans,
        }


def _percentile(sorted_values, pct):
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))))
    return round(sorted_values[index], 2)


def summarize_traces(trace_dir, *, versions=None, system_metrics=None):
    """Aggregate persisted traces into harness + system observability metrics and alert state."""
    folder = Path(trace_dir)
    traces = []
    if folder.is_dir():
        for path in sorted(folder.glob("*.json")):
            try:
                traces.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue

    total = len(traces)
    blocked = 0
    shacl_non_conformant = 0
    shacl_violation_counts = {}
    glossary_ambiguous_hits = 0
    cluster_hits = {}
    llm_sources = {}
    latencies = []
    unexpected_writes = 0
    span_errors = 0

    for item in traces:
        trace_obj = item.get("trace") or {}
        if trace_obj.get("status") == "BLOCKED" or item.get("blocked_actions"):
            blocked += 1
        if item.get("write_actions"):
            unexpected_writes += len(item["write_actions"])

        source = (item.get("understanding") or {}).get("source", "unknown")
        llm_sources[source] = llm_sources.get(source, 0) + 1

        obs = trace_obj.get("observability") or {}
        if isinstance(obs.get("total_duration_ms"), (int, float)):
            latencies.append(float(obs["total_duration_ms"]))
        for sp in obs.get("spans") or []:
            if sp.get("status") == "ERROR":
                span_errors += 1

        layers = trace_obj.get("guardrail_layers") or {}
        l1 = layers.get("layer_1_glossary") or {}
        if l1.get("ambiguous_clusters"):
            glossary_ambiguous_hits += 1
            for cluster in l1["ambiguous_clusters"]:
                cluster_hits[cluster] = cluster_hits.get(cluster, 0) + 1

        l4 = layers.get("layer_4_shacl") or {}
        if l4 and not l4.get("conforms", True):
            shacl_non_conformant += 1
            for violation in l4.get("violations") or []:
                msg = violation.get("message", "Unknown violation")
                shacl_violation_counts[msg] = shacl_violation_counts.get(msg, 0) + 1

    latencies.sort()
    p95 = _percentile(latencies, 95)
    error_rate = round(span_errors / total, 4) if total else 0.0

    active_alerts = []
    if unexpected_writes > ALERT_POLICY["thresholds"]["max_unexpected_write_actions"]:
        active_alerts.append({
            "severity": "CRITICAL",
            "code": "UNEXPECTED_WRITE_EXECUTION",
            "message": f"Detected {unexpected_writes} executed write action(s) in preview-only pilot.",
        })
    if error_rate > ALERT_POLICY["thresholds"]["max_error_rate"]:
        active_alerts.append({
            "severity": "HIGH",
            "code": "SPAN_ERROR_RATE_EXCEEDED",
            "message": f"Span error rate {error_rate:.2%} exceeds threshold.",
        })
    if p95 > ALERT_POLICY["thresholds"]["max_p95_latency_ms"]:
        active_alerts.append({
            "severity": "MEDIUM",
            "code": "P95_LATENCY_EXCEEDED",
            "message": f"p95 latency {p95} ms exceeds {ALERT_POLICY['thresholds']['max_p95_latency_ms']} ms.",
        })

    return {
        "harness_observability": {
            "total_traces": total,
            "blocked_count": blocked,
            "completed_count": total - blocked,
            "block_rate": round(blocked / total, 4) if total else 0.0,
            "unexpected_write_actions": unexpected_writes,
            "span_errors": span_errors,
            "error_rate": error_rate,
            "latency_ms": {
                "avg": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
                "p50": _percentile(latencies, 50),
                "p95": p95,
                "max": round(latencies[-1], 2) if latencies else 0.0,
            },
            "llm_sources": llm_sources,
            "guardrail_metrics": {
                "glossary_ambiguous_tickets": glossary_ambiguous_hits,
                "ambiguous_cluster_hits": cluster_hits,
                "shacl_non_conformant_tickets": shacl_non_conformant,
                "shacl_violations_by_rule": shacl_violation_counts,
            },
        },
        "system_observability": system_metrics or {
            "service": "northstar-operations-pilot",
            "http_requests_total": 0,
            "http_errors_total": 0,
            "avg_http_latency_ms": 0.0,
        },
        "versions": versions or {},
        "telemetry_sinks": configured_telemetry_sinks(),
        "alerting": {
            "status": "ALERT" if active_alerts else "HEALTHY",
            "active_alerts": active_alerts,
            "owner": ALERT_POLICY["owner"],
            "thresholds": ALERT_POLICY["thresholds"],
            "rollback_playbook": ALERT_POLICY["rollback_playbook"],
        },
    }
