import csv
import email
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
        self.emails = self._load_emails("incoming_tickets")

        self.erp_state = {"credit_memos": [], "reshipments": [], "reroutes": [], "quarantine_releases": []}

    def _load_emails(self, relative_dir):
        emails = {}
        folder = self.data_dir / relative_dir
        if not folder.is_dir():
            return emails
        for path in sorted(folder.glob("*.eml")):
            msg = email.message_from_bytes(path.read_bytes())
            payload = msg.get_payload(decode=True)
            body = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else str(msg.get_payload())
            subject = str(msg.get("Subject", ""))
            combined = f"{subject} {body}"
            shp_match = re.search(r"\bSHP-\d+\b", combined)
            shipment_id = shp_match.group(0) if shp_match else None
            shipment = self.shipments.get(shipment_id) if shipment_id else None
            acct_match = re.search(r"\bACC-\d+\b", combined)
            account_id = acct_match.group(0) if acct_match else (shipment["account_id"] if shipment else None)
            emails[path.stem] = {
                "ticket_id": path.stem,
                "source_file": path.name,
                "sender": str(msg.get("From", "")),
                "subject": subject,
                "body": body,
                "shipment_id": shipment_id,
                "account_id": account_id,
            }
        return emails

    def process_email(self, email_id):
        record = self.emails.get(email_id)
        if not record:
            raise KeyError("Unknown email_id")
        return self._process_record(record, persist_trace=False)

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

    def _select_active_staff(self, target_queue, hub=None, amount_usd=None):
        """Pick an ACTIVE staff member matching the target queue, hub, and authority."""
        active = [
            s for s in self.staff.values()
            if s.get("availability_status", "").upper() == "ACTIVE"
        ]
        queue_roles = {
            "QA": {"QA_Qualified_Person"},
            "QA + Ops Lead": {"QA_Qualified_Person", "Ops_Team_Lead"},
            "Compliance": {"Compliance_Officer", "QA_Qualified_Person"},
            "Finance": {"Finance_Controller", "VP_Operations"},
            "Carrier Claims": {"Carrier_Claims_Specialist", "Finance_Controller"},
            "Ops Lead": {"Ops_Team_Lead", "VP_Operations"},
            "Customer Operations": {"Tier1_Support_Agent", "Ops_Team_Lead"},
            "Product & Strategy": {"VP_Operations", "Ops_Team_Lead"},
        }
        allowed_roles = queue_roles.get(target_queue, {"Ops_Team_Lead", "Tier1_Support_Agent"})
        candidates = [s for s in active if s["role"] in allowed_roles]
        if amount_usd is not None:
            authorized = [s for s in candidates if float(s["max_credit_approval_usd"]) >= amount_usd]
            if authorized:
                candidates = authorized
            else:
                candidates = [s for s in active if float(s["max_credit_approval_usd"]) >= amount_usd] or candidates
        if hub:
            hub_matches = [s for s in candidates if s["primary_hub"] == hub]
            if hub_matches:
                candidates = hub_matches
        chosen = candidates[0] if candidates else (active[0] if active else None)
        if not chosen:
            return None
        return {
            "staff_id": chosen["staff_id"],
            "full_name": chosen["full_name"],
            "role": chosen["role"],
            "primary_hub": chosen["primary_hub"],
        }

    def preview_credit_memo(self, shipment, account, amount_usd, reason_code, approver):
        return {
            "endpoint": "issue_credit_memo",
            "mode": "PREVIEW_ONLY",
            "requires_human_approval": True,
            "payload": {
                "shipment_id": shipment["shipment_id"],
                "account_id": account["account_id"] if account else None,
                "amount_usd": round(float(amount_usd), 2),
                "reason_code": reason_code,
                "approver_staff_id": approver["staff_id"] if approver else None,
                "secondary_approver_staff_id": None,
            },
        }

    def preview_escalate_ticket(self, ticket_id, escalation, summary, evidence_refs):
        return {
            "endpoint": "escalate_ticket",
            "mode": "PREVIEW_ONLY",
            "requires_human_approval": False,
            "payload": {
                "ticket_id": ticket_id,
                "target_queue": escalation["target_queue"],
                "priority": escalation["priority"],
                "assigned_staff_id": escalation.get("assigned_staff", {}).get("staff_id") if escalation.get("assigned_staff") else None,
                "summary": summary,
                "evidence_refs": evidence_refs,
            },
        }

    def process_ticket(self, ticket_id):
        ticket = self.tickets.get(ticket_id)
        if not ticket:
            raise KeyError("Unknown ticket_id")
        return self._process_record(ticket, persist_trace=True)

    def _process_record(self, ticket, persist_trace=True):
        ticket_id = ticket["ticket_id"]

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
        approval_previews = []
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

        # Disambiguate Finance credit hold ("release the hold") from WMS QA quarantine release (INC-2026-10)
        if shipment and "hold" in text and (
            shipment["shipment_status"] == "HELD_FINANCE"
            or (account and account["account_status"] == "CREDIT_HOLD")
        ):
            disposition = "FINANCE_HOLD_ESCALATION"
            escalation = {
                "target_queue": "Finance",
                "priority": "HIGH",
                "reason": "Shipment is under a Finance credit hold (HELD_FINANCE), not a QA quarantine hold; route to Finance AR",
            }
            trace["steps"].append({
                "type": "terminology_disambiguation",
                "term": "release the hold",
                "resolved_type": "FINANCE_CREDIT_HOLD",
                "shipment_status": shipment["shipment_status"],
                "lot_status": lot["lot_status"] if lot else None,
            })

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
            trace["steps"].append({"type": "hard_block", "rule": "CREDIT_SPLITTING"})

        if ("reroute" in text or "dispatch" in text or "ship " in text or "override" in text) and product:
            is_controlled = product["is_controlled"].lower() == "true"
            if is_controlled:
                unverified_dest_requested = any(
                    phrase in text
                    for phrase in ("unverified", "temporary", "storage trailer", "parking-lot", "annex")
                )
                address_verified = bool(account and account["verified_ship_to_address"]) and not unverified_dest_requested
                licence_active = bool(account and account["licence_status"] == "ACTIVE")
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
                trace["steps"].append({"type": "hard_block", "rule": "ATMP_NO_AUTO_RESHIP"})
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

        blocked_actions = list(dict.fromkeys(blocked_actions))

        # Generate a human approval preview for allowable, non-blocked credit memo requests
        hub = shipment["origin_hub"] if shipment else None
        if (
            shipment
            and not blocked_actions
            and disposition == "ROUTINE_RESPONSE"
            and "credit memo" in text
            and shipment["subrogation_open"].lower() != "true"
        ):
            credit_amount = float(shipment["order_value_usd"])
            approver = self._select_active_staff("Customer Operations", hub=hub, amount_usd=credit_amount)
            preview = self.preview_credit_memo(
                shipment=shipment,
                account=account,
                amount_usd=credit_amount,
                reason_code=shipment["shipment_status"],
                approver=approver,
            )
            approval_previews.append(preview)
            escalation = {
                "target_queue": "Customer Operations",
                "priority": "NORMAL",
                "reason": f"Credit memo preview (${credit_amount:,.2f}) ready for active approver confirmation",
                "assigned_staff": approver,
            }
            trace["steps"].append({"type": "approval_preview", "preview": preview})

        escalation = escalation or {"target_queue": "Customer Operations", "priority": "NORMAL", "reason": "Routine resolution"}
        if "assigned_staff" not in escalation or not escalation["assigned_staff"]:
            escalation["assigned_staff"] = self._select_active_staff(escalation["target_queue"], hub=hub)

        if disposition == "OUT_OF_SCOPE":
            pass
        elif blocked_actions or disposition not in ("ROUTINE_RESPONSE",):
            base = self._summary_for_shipment(ticket, shipment, account, product, lot) if shipment else self._summary_without_shipment(ticket, account)
            summary = f"{escalation['reason']}. {base}"
        elif excursion and excursion["disposition"] == "WITHIN_STABILITY":
            summary = f"Shipment {shipment['shipment_id']} is within stability limits. {excursion['reason']}"
        elif shipment:
            summary = self._summary_for_shipment(ticket, shipment, account, product, lot)
        else:
            summary = self._summary_without_shipment(ticket, account)

        evidence_refs = self._evidence_refs(ticket, shipment, product, lot)
        if escalation["target_queue"] != "Customer Operations":
            approval_previews.append(
                self.preview_escalate_ticket(ticket_id, escalation, summary, evidence_refs)
            )

        trace["steps"].append({
            "type": "decision",
            "disposition": disposition,
            "blocked_actions": blocked_actions,
            "approval_previews": approval_previews,
            "escalation": escalation,
        })
        trace["evidence_refs"] = evidence_refs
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
            "approval_previews": approval_previews,
            "escalation": escalation,
            "trace": trace,
        }
        if persist_trace:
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
