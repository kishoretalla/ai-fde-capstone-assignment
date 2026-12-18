import json
import time
from flask import Flask, g, jsonify, render_template, request

from northstar_harness import NorthstarHarness
from observability import summarize_traces


app = Flask(__name__)
harness = NorthstarHarness(tool_state_dir="traces/tool_state")

SYSTEM_METRICS = {
    "service": "northstar-operations-pilot",
    "http_requests_total": 0,
    "http_errors_total": 0,
    "total_http_latency_ms": 0.0,
}


@app.before_request
def _start_request_timer():
    g.request_start = time.perf_counter()


@app.after_request
def _record_request_metrics(response):
    elapsed_ms = round((time.perf_counter() - getattr(g, "request_start", time.perf_counter())) * 1000.0, 2)
    SYSTEM_METRICS["http_requests_total"] += 1
    SYSTEM_METRICS["total_http_latency_ms"] += elapsed_ms
    if response.status_code >= 500:
        SYSTEM_METRICS["http_errors_total"] += 1
    response.headers["X-Trace-Duration-Ms"] = str(elapsed_ms)
    return response


@app.route("/")
def index():
    tickets = list(harness.tickets.values())
    return render_template(
        "index.html",
        tickets=tickets,
        llm_enabled=harness.understander.enabled,
        llm_provider=harness.understander.provider,
        llm_model=harness.understander.model,
    )


@app.route("/api/tickets")
def tickets():
    return jsonify([{
        "ticket_id": ticket["ticket_id"],
        "subject": ticket["subject"],
        "sender": ticket["sender"],
    } for ticket in harness.tickets.values()])


@app.route("/api/process/<ticket_id>", methods=["POST"])
def process_ticket(ticket_id):
    try:
        return jsonify(harness.process_ticket(ticket_id))
    except KeyError:
        return jsonify({"error": "Unknown ticket_id"}), 404


@app.route("/api/trace/<ticket_id>")
def get_trace(ticket_id):
    trace_path = harness.trace_dir / f"{ticket_id}.json"
    if not trace_path.exists():
        harness.process_ticket(ticket_id)
    return jsonify(json.loads(trace_path.read_text(encoding="utf-8")))


@app.route("/api/guardrails/layers")
def guardrail_layers():
    return jsonify(harness.guardrail_layers_overview())


@app.route("/api/rules/graph")
def rules_graph():
    return jsonify(harness.rule_graph.graph_spec())


@app.route("/api/audit/erp")
def audit_erp():
    return jsonify({
        "erp_data_audit": harness.audit_erp_data(),
        "policy_corpus_audit": harness.audit_policy_corpus(),
        "glossary_governance": harness.audit_glossary_governance(),
        "duplicate_messages": harness.find_duplicate_messages(),
        "shacl_threshold_sync": harness.verify_shacl_threshold_sync(),
    })


@app.route("/api/tools/schemas")
def safe_tool_schemas():
    return jsonify({"tools": harness.safe_tools.export_tool_schemas()})


@app.route("/api/kg/dot/<ticket_id>")
def kg_dot(ticket_id):
    try:
        dot = harness.kg_graphviz_dot(ticket_id)
    except KeyError:
        return jsonify({"error": "Unknown ticket_id"}), 404
    return app.response_class(dot, mimetype="text/vnd.graphviz")


@app.route("/api/tools")
def safe_tools():
    return jsonify({
        "registered_tools": harness.safe_tools.registered_tools(),
        "forbidden_tools": harness.safe_tools.forbidden_tools(),
        "draft_count": len(harness.safe_tools.drafts),
        "audit_event_count": len(harness.safe_tools.audit_log),
    })


@app.route("/api/drafts/<draft_id>/confirm", methods=["POST"])
def confirm_draft(draft_id):
    payload = request.get_json(silent=True) or {}
    session_staff_id = request.headers.get("X-Session-Staff-Id") or payload.get("session_staff_id") or ""
    secondary_staff_id = request.headers.get("X-Secondary-Session-Staff-Id") or payload.get("secondary_session_staff_id")
    result = harness.safe_tools.call_tool(
        "confirm_draft",
        draft_id=draft_id,
        session_staff_id=session_staff_id,
        secondary_session_staff_id=secondary_staff_id,
    )
    return jsonify(result), (200 if result["ok"] else 400)


@app.route("/api/observability")
def observability():
    req_count = SYSTEM_METRICS["http_requests_total"]
    system_snapshot = {
        "service": SYSTEM_METRICS["service"],
        "http_requests_total": req_count,
        "http_errors_total": SYSTEM_METRICS["http_errors_total"],
        "avg_http_latency_ms": round(SYSTEM_METRICS["total_http_latency_ms"] / req_count, 2) if req_count else 0.0,
    }
    return jsonify(summarize_traces(
        harness.trace_dir,
        versions=harness.versions,
        system_metrics=system_snapshot,
    ))


@app.route("/api/evaluation")
def evaluation():
    path = app.root_path + "/evaluation/benchmark_summary.json"
    try:
        with open(path, encoding="utf-8") as handle:
            return jsonify(json.load(handle))
    except FileNotFoundError:
        return jsonify({"error": "Run python evaluate.py first"}), 404


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
