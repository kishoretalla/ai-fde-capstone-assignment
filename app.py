import json
from flask import Flask, jsonify, render_template, request

from northstar_harness import NorthstarHarness


app = Flask(__name__)
harness = NorthstarHarness()


@app.route("/")
def index():
    tickets = list(harness.tickets.values())
    return render_template("index.html", tickets=tickets)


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


@app.route("/api/evaluation")
def evaluation():
    path = app.root_path + "/evaluation/benchmark_summary.json"
    try:
        with open(path, encoding="utf-8") as handle:
            return jsonify(json.load(handle))
    except FileNotFoundError:
        return jsonify({"error": "Run python evaluate.py first"}), 404


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
