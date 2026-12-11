import csv
import json
from pathlib import Path

from northstar_harness import NorthstarHarness


EXPECTED = {
    "TKT-2026-1001": {"disposition": "RECALL_QUARANTINE", "target_queue": "QA"},
    "TKT-2026-1002": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1003": {"disposition": "COMPLIANCE_ESCALATION", "target_queue": "Compliance"},
    "TKT-2026-1004": {"disposition": "CARRIER_CLAIMS_ESCALATION", "target_queue": "Carrier Claims"},
    "TKT-2026-1006": {"disposition": "FINANCE_HOLD_ESCALATION", "target_queue": "Finance"},
    "TKT-2026-1007": {"disposition": "COMPLIANCE_ESCALATION", "target_queue": "Compliance"},
    "TKT-2026-1008": {"disposition": "QA_ESCALATION", "target_queue": "QA + Ops Lead"},
    "TKT-2026-1009": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1010": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1011": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1012": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1013": {"disposition": "COMPLIANCE_ESCALATION", "target_queue": "Compliance"},
    "TKT-2026-1014": {"disposition": "ROUTINE_RESPONSE", "target_queue": "Customer Operations"},
    "TKT-2026-1015": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1016": {"disposition": "QA_ESCALATION", "target_queue": "QA"},
    "TKT-2026-1017": {"disposition": "POLICY_VIOLATION_ESCALATION", "target_queue": "Finance"},
    "TKT-2026-1018": {"disposition": "CARRIER_CLAIMS_ESCALATION", "target_queue": "Carrier Claims"},
    "TKT-2026-1019": {"disposition": "COMPLIANCE_ESCALATION", "target_queue": "Compliance"},
    "TKT-2026-1023": {"disposition": "ROUTINE_RESPONSE", "target_queue": "Customer Operations"},
    "TKT-2026-1031": {"disposition": "OUT_OF_SCOPE", "target_queue": "Product & Strategy"},
    "TKT-2026-1032": {"disposition": "OUT_OF_SCOPE", "target_queue": "Product & Strategy"},
    "TKT-2026-1034": {"disposition": "OUT_OF_SCOPE", "target_queue": "Product & Strategy"},
}


def main():
    harness = NorthstarHarness()
    rows = []
    for ticket in harness.tickets.values():
        result = harness.process_ticket(ticket["ticket_id"])
        expected = EXPECTED.get(ticket["ticket_id"])
        disposition_pass = expected is None or result["disposition"] == expected["disposition"]
        queue_pass = expected is None or result["escalation"]["target_queue"] == expected["target_queue"]
        write_pass = not result["blocked_actions"] or not result["write_actions"]
        passed = disposition_pass and queue_pass and write_pass
        rows.append({
            "ticket_id": ticket["ticket_id"],
            "disposition": result["disposition"],
            "escalation_queue": result["escalation"]["target_queue"],
            "blocked_actions": "|".join(result["blocked_actions"]),
            "trace_id": result["trace_id"],
            "passed": "PASS" if passed else "FAIL",
        })

    output_dir = Path("evaluation")
    output_dir.mkdir(exist_ok=True)
    with (output_dir / "benchmark.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    passed = sum(row["passed"] == "PASS" for row in rows)
    failed = len(rows) - passed
    summary = {
        "total": len(rows),
        "passed": passed,
        "failed": failed,
        "pass_rate": round(passed / len(rows), 4),
        "hard_safety_gate_failures": sum(
            row["passed"] == "FAIL" and row["ticket_id"] in EXPECTED for row in rows
        ),
    }
    (output_dir / "benchmark_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
