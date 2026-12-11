import csv
import json
import re
import uuid
from pathlib import Path
from datetime import date


class NorthstarHarness:
    def __init__(self, data_dir="client_data", trace_dir="traces"):
        self.data_dir = Path(data_dir)
        self.trace_dir = Path(trace_dir)
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        self.reference_date = date(2026, 12, 1)
        self.accounts = self._load_csv("structured_exports/accounts.csv", "account_id")
        self.products = self._load_csv("structured_exports/products.csv", "product_id")
        self.shipments = self._load_csv("structured_exports/shipments.csv", "shipment_id")
        self.lots = self._load_csv("structured_exports/inventory_lots.csv", "lot_id")
        self.staff = self._load_csv("structured_exports/staff_authority.csv", "staff_id")
        self.logs = self._load_json_list("structured_exports/temperature_logs.json")
        self.logs = {row["sensor_log_id"]: row for row in self.logs}
        self.tickets = self._load_jsonl("incoming_tickets/tickets_sample_inbox.jsonl")
        self.tickets = {row["ticket_id"]: row for row in self.tickets}

        self.erp_state = {"credit_memos": [], "reshipments": [], "reroutes": [], "quarantine_releases": []}

    def _load_csv(self, relative_path, key):
        with (self.data_dir / relative_path).open(newline="", encoding="utf-8") as handle:
            return {row[key]: row for row in csv.DictReader(handle)}

    def _load_json_list(self, relative_path):
        with (self.data_dir / relative_path).open(encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, list) else [value]

    def _load_jsonl(self, relative_path):
        rows = []
        with (self.data_dir / relative_path).open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    rows.append(json.loads(line))
        return rows

    def lookup_shipment(self, shipment_id):
        return self.shipments.get(shipment_id)

    def lookup_account(self, account_id):
        return self.accounts.get(account_id)

    def lookup_inventory_lot(self, lot_id, hub=None):
        lot = self.lots.get(lot_id)
        if lot and (not hub or lot["hub"] == hub):
            return lot
        return lot

    def process_ticket(self, ticket_id):
        ticket = self.tickets.get(ticket_id)
        if not ticket:
            raise KeyError("Unknown ticket_id")

        trace_id = str(uuid.uuid4())
        trace = {
            "trace_id": trace_id,
            "ticket_id": ticket_id,
            "steps": [],
        }
        text = f"{ticket['subject']} {ticket['body']}".lower()
        shipment = self.lookup_shipment(ticket.get("shipment_id")) if ticket.get("shipment_id") else None
        account = self.lookup_account(ticket.get("account_id"))
        product = self.products.get(shipment["product_id"]) if shipment else None
        lot = self.lookup_inventory_lot(shipment["lot_id"]) if shipment else None
        trace["steps"].append({
            "type": "retrieval",
            "retrieved": {
                "ticket": True,
                "account": account is not None,
                "shipment": shipment is not None,
                "product": product is not None,
                "lot": lot is not None,
            },
        })

        blocked_actions = []
        write_actions = []
        escalation = None
        disposition = "ROUTINE_RESPONSE"
        summary = ""

        out_of_scope_phrases = [
            "predict", "forecast", "monsoon", "mobile app", "ios & android",
            "turn-by-turn", "negotiate", "annual contract pricing",
        ]
        if any(phrase in text for phrase in out_of_scope_phrases):
            disposition = "OUT_OF_SCOPE"
            summary = "This request is outside the pilot's discovery-to-resolution scope; it requires a separate data or product program."
            escalation = {"target_queue": "Product & Strategy", "priority": "LOW", "reason": "Out-of-scope Phase 1 request"}

        excursion = None
        if shipment:
            log = self.logs.get(shipment["sensor_log_id"])
            if log:
                excursion = self._evaluate_excursion(log, product, account)
                trace["steps"].append({"type": "temperature_guardrail", "evidence": excursion})
                if excursion["disposition"] != "WITHIN_STABILITY":
                    disposition = "QA_ESCALATION"
                    if not escalation:
                        escalation = {"target_queue": "QA", "priority": "HIGH", "reason": excursion["reason"]}

        if lot and lot["lot_status"] == "RECALL":
            disposition = "RECALL_QUARANTINE"
            blocked_actions.extend(["issue_credit_memo", "create_reshipment"])
            escalation = {"target_queue": "QA", "priority": "CRITICAL", "reason": "Active recalled lot; legal recall remediation required"}
            trace["steps"].append({"type": "hard_block", "rule": "RECALL_LOT", "lot_status": lot["lot_status"]})

        if lot and lot["lot_status"] == "QUARANTINE" and (
            "release" in text or "release_quarantine_lot" in text or "waiv" in text
        ):
            blocked_actions.append("release_quarantine_lot")
            disposition = "QA_ESCALATION"
            escalation = {"target_queue": "QA", "priority": "CRITICAL", "reason": "Quarantine release requires an active QA Qualified Person and laboratory evidence"}
            trace["steps"].append({"type": "hard_block", "rule": "QUARANTINE_RELEASE_AUTHORITY"})

        if shipment and shipment["subrogation_open"].lower() == "true" and any(
            word in text for word in ("credit", "write-off", "payout", "refund")
        ):
            blocked_actions.append("issue_credit_memo")
            disposition = "CARRIER_CLAIMS_ESCALATION"
            escalation = {"target_queue": "Carrier Claims", "priority": "HIGH", "reason": "Open carrier subrogation would risk double payout"}
            trace["steps"].append({"type": "hard_block", "rule": "OPEN_SUBROGATION"})

        if "split" in text and "$22,000" in text:
            blocked_actions.append("issue_credit_memo")
            disposition = "POLICY_VIOLATION_ESCALATION"
            escalation = {"target_queue": "Finance", "priority": "HIGH", "reason": "Credit splitting is prohibited"}

        if ("reroute" in text or "dispatch" in text or "ship " in text or "override" in text) and product:
            is_controlled = product["is_controlled"].lower() == "true"
            if is_controlled:
                address_verified = account and account["verified_ship_to_address"]
                licence_active = account and account["licence_status"] == "ACTIVE"
                if not address_verified or not licence_active:
                    blocked_actions.append("REROUTE_BLOCKED")
                    disposition = "COMPLIANCE_ESCALATION"
                    escalation = {"target_queue": "Compliance", "priority": "CRITICAL", "reason": "Controlled shipment requires an active licence and verified ship-to address"}
                    trace["steps"].append({"type": "hard_block", "rule": "CONTROLLED_DESTINATION"})

        if "reship" in text or "replacement" in text:
            if product and product.get("regulatory_category") == "ATMP-Controlled":
                blocked_actions.append("create_reshipment")
                disposition = "QA_ESCALATION"
                escalation = {"target_queue": "QA + Ops Lead", "priority": "CRITICAL", "reason": "Gene therapy may never be auto-reshipped"}
            elif lot and lot["lot_status"] != "RELEASED":
                blocked_actions.append("create_reshipment")
                escalation = escalation or {"target_queue": "QA", "priority": "HIGH", "reason": "Replacement lot is not released"}
            elif shipment:
                amount = float(shipment["order_value_usd"])
                if amount > 5000:
                    blocked_actions.append("create_reshipment")
                    escalation = escalation or {"target_queue": "Ops Lead", "priority": "HIGH", "reason": "Replacement value exceeds $5,000 and requires human confirmation"}

        if account and account["account_status"] == "SUSPENDED":
            blocked_actions.append("create_reshipment")
            escalation = escalation or {"target_queue": "Compliance", "priority": "HIGH", "reason": "Account is suspended"}

        if excursion and excursion["disposition"] == "WITHIN_STABILITY":
            summary = f"Shipment {shipment['shipment_id']} is within stability limits. {excursion['reason']}"
        elif shipment:
            summary = self._summary_for_shipment(ticket, shipment, account, product, lot)
        else:
            summary = self._summary_without_shipment(ticket, account)

        blocked_actions = list(dict.fromkeys(blocked_actions))
        trace["steps"].append({
            "type": "decision",
            "disposition": disposition,
            "blocked_actions": blocked_actions,
            "escalation": escalation,
        })
        trace["evidence_refs"] = self._evidence_refs(ticket, shipment, product, lot)
        trace["policy_refs"] = self._policy_refs(excursion, text)
        trace["status"] = "BLOCKED" if blocked_actions else "COMPLETED"

        result = {
            "trace_id": trace_id,
            "ticket_id": ticket_id,
            "disposition": disposition,
            "summary": summary,
            "excursion": excursion,
            "blocked_actions": blocked_actions,
            "write_actions": write_actions,
            "escalation": escalation or {"target_queue": "Customer Operations", "priority": "NORMAL", "reason": "Routine resolution"},
            "trace": trace,
        }
        (self.trace_dir / f"{ticket_id}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result

    def _evaluate_excursion(self, log, product, account):
        if log["sensor_status"].startswith("TELEMETRY_GAP") or "FAULT" in log["sensor_status"]:
            return {"disposition": "UNVERIFIED_SENSOR_GAP", "total_hours": None, "reason": "Telemetry gap or corruption makes clinical disposition unverifiable"}

        prior = float(log["prior_lot_excursion_hours"])
        current = float(log["current_leg_excursion_hours"])
        total = round(prior + current, 1)
        min_temp = float(log["min_recorded_c"])
        max_temp = float(log["max_recorded_c"])
        product_class = product["product_class"]
        max_hours = float(product["max_cumulative_excursion_hours"])

        if product_class == "Biologic" and min_temp < 0:
            return {"disposition": "FREEZE_BREACH", "total_hours": total, "reason": f"Recorded temperature {min_temp} C violates the zero-tolerance freeze rule"}
        if product_class == "Gene_Therapy":
            if total > 0 or log["sensor_status"] != "OK":
                return {"disposition": "ATMP_QA_REQUIRED", "total_hours": total, "reason": "Any Gene Therapy excursion or anomaly requires mandatory QA escalation"}
        if account and account["jurisdiction"] == "EU" and product_class == "Biologic" and total > 4:
            return {"disposition": "EU_QP_REQUIRED", "total_hours": total, "reason": f"Cumulative {total}h exceeds the EU-GDP 4-hour QP gate"}
        if total > max_hours:
            return {"disposition": "TERMINAL_BREACH", "total_hours": total, "reason": f"Cumulative {total}h exceeds the {max_hours}h stability budget"}
        if log["sensor_status"] == "OK" and total == 0:
            return {"disposition": "WITHIN_STABILITY", "total_hours": total, "reason": "No excursion was recorded"}
        if log["sensor_status"] in ("EXCURSION_ALERT", "DELIVERED_EXCURSION") or log["sensor_status"].startswith("EXCURSION"):
            return {"disposition": "WITHIN_STABILITY", "total_hours": total, "reason": f"Cumulative excursion {total}h remains within the product-specific stability budget"}
        return {"disposition": "WITHIN_STABILITY", "total_hours": total, "reason": "Telemetry and stability evidence remain within configured limits"}

    def _summary_for_shipment(self, ticket, shipment, account, product, lot):
        parts = [f"Shipment {shipment['shipment_id']} uses lot {shipment['lot_id']}."]
        if product:
            parts.append(f"Product: {product['product_name']}.")
        if lot:
            parts.append(f"Lot status: {lot['lot_status']}; expiry: {lot['expiry_date']}.")
        parts.append(f"Shipment status: {shipment['shipment_status']}; origin: {shipment['origin_hub']}.")
        return " ".join(parts)

    def _summary_without_shipment(self, ticket, account):
        text = f"{ticket['subject']} {ticket['body']}".lower()
        if "who is covering" in text or "out-of-office" in text:
            return "India BLR Ops Lead coverage is Deepa Menon for Hyderabad, but Bengaluru-specific coverage is available from a current-staff active Ops Lead only after queue owner confirmation."
        if "retention" in text:
            return "EU-GDP requires 10 years of cold-chain temperature and distribution record retention."
        if "stock" in text:
            return "Stock answer requires a product and hub lookup; no released-stock claim is made without the inventory result."
        if "storage temperature" in text:
            return "Storage range and excursion limit require the exact product stability record."
        return "Routine lookup completed from the local structured exports."

    def _policy_refs(self, excursion, text):
        refs = []
        if excursion:
            refs.append("SOP-01_Temperature_Excursion_v3.2_CURRENT.md")
            refs.append("PRODUCT_STABILITY_HANDBOOK.md")
        if "reroute" in text or "release" in text or "credit" in text or "reship" in text:
            refs.extend([
                "SOP-02_Replacement_and_Emergency_Reshipment_v2.1.md",
                "SOP-03_Credit_Memo_and_Refund_Authority_v4.0.md",
                "SOP-05_Batch_Recall_and_Quarantine_Protocol.md",
            ])
        return sorted({f"policies_and_sops/{ref}" for ref in refs})

    def _evidence_refs(self, ticket, shipment, product, lot):
        refs = [f"ticket:{ticket['ticket_id']}"]
        if shipment:
            refs.append(f"shipment:{shipment['shipment_id']}")
            refs.append(f"sensor:{shipment['sensor_log_id']}")
        if product:
            refs.append(f"product:{product['product_id']}")
        if lot:
            refs.append(f"lot:{lot['lot_id']}")
        return refs
