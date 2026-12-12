import csv
import email
import json
import re
import uuid
from pathlib import Path
from datetime import date

from knowledge_layers import GlossaryLayer, KnowledgeGraphLayer, OntologyLayer
from observability import TraceRecorder, build_version_manifest, mask_pii
from shacl_guardrails import SHAPES, validate_actions, validate_credit_preview
from ticket_understanding import TicketUnderstander


class NorthstarHarness:
    def __init__(
        self,
        data_dir="client_data",
        trace_dir="traces",
        use_llm=None,
        llm_provider=None,
        llm_model=None,
        llm_base_url=None,
        understander=None,
    ):
        self.data_dir = Path(data_dir)
        self.trace_dir = Path(trace_dir)
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        self.reference_date = date(2026, 12, 1)
        self.understander = understander or TicketUnderstander(
            enabled=use_llm,
            provider=llm_provider,
            model=llm_model,
            base_url=llm_base_url,
        )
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

        self.glossary_layer = GlossaryLayer()
        self.ontology_layer = OntologyLayer()
        self.credit_splitting_rule = next(
            (
                rule for rule in self.ontology_layer.rules_for_actions(["issue_credit_memo"])
                if rule["rule_code"] == "CREDIT_SPLITTING"
            ),
            None,
        )
        self.knowledge_graph = KnowledgeGraphLayer(
            accounts=self.accounts,
            products=self.products,
            shipments=self.shipments,
            lots=self.lots,
            staff=self.staff,
            logs=self.logs,
        )
        self.versions = build_version_manifest(
            self.data_dir,
            llm_provider=self.understander.provider if self.understander.enabled else "disabled",
            llm_model=self.understander.model if self.understander.enabled else "rule-based-fallback",
            glossary_version=self.glossary_layer.version,
            ontology_version=self.ontology_layer.version,
        )

        self.erp_state = {"credit_memos": [], "reshipments": [], "reroutes": [], "quarantine_releases": []}

    def guardrail_layers_overview(self):
        """Return metadata for all 4 Session 4 guardrail layers and version manifest."""
        return {
            "layer_1_glossary": self.glossary_layer.summary(),
            "layer_2_ontology": self.ontology_layer.summary(),
            "layer_3_knowledge_graph": self.knowledge_graph.summary(),
            "layer_4_shacl": {
                "layer": "L4_SHACL_BOUNCER",
                "source_file": "action_shapes.ttl",
                "triple_count": len(SHAPES),
                "shapes": ["ActionShape", "CreditPreviewShape"],
            },
            "versions": self.versions,
        }

    def _decode_email_body(self, msg):
        """Return readable plain-text email content for bounded SLM/fallback parsing."""
        part = None
        for preferred_type in ("text/plain", "text/html"):
            for candidate in msg.walk():
                if candidate.get_content_type() == preferred_type and not candidate.get_filename():
                    part = candidate
                    break
            if part is not None:
                break
        if part is None:
            part = msg

        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = part.get_content_charset() or "utf-8"
            body = payload.decode(charset, errors="replace")
        else:
            body = str(part.get_payload() or "")

        if part.get_content_type() == "text/html":
            body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body, flags=re.IGNORECASE | re.DOTALL)
            body = re.sub(r"<[^>]+>", " ", body)
            body = re.sub(r"&nbsp;", " ", body)
            body = re.sub(r"&#0*32;", " ", body)
            body = re.sub(r"\s+", " ", body).strip()
        return body

    def _load_emails(self, relative_dir):
        emails = {}
        folder = self.data_dir / relative_dir
        if not folder.is_dir():
            return emails
        for path in sorted(folder.glob("*.eml")):
            msg = email.message_from_bytes(path.read_bytes())
            body = self._decode_email_body(msg)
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
        recorder = TraceRecorder(trace_id=trace_id, ticket_id=ticket_id, versions=self.versions)
        trace = {
            "trace_id": trace_id,
            "ticket_id": ticket_id,
            "steps": [],
        }
        text = f"{ticket['subject']} {ticket['body']}".lower()
        with recorder.span("harness.ticket_understanding", layer="harness", attributes={"ticket_id": ticket_id}) as sp:
            understanding = self.understander.understand(ticket)
            sp["attributes"].update({
                "source": understanding.get("source", "fallback"),
                "primary_intent": understanding.get("primary_intent"),
                "requested_actions": understanding.get("requested_actions") or [],
                "prompt_injection_detected": bool(understanding.get("prompt_injection_detected")),
            })
        extracted = understanding.get("extracted_entities") or {}
        trace["steps"].append({
            "type": "ticket_understanding",
            "understanding": understanding,
        })
        trace["steps"].append({
            "type": "llm_guardrail_assessment",
            "prompt_injection_detected": understanding.get("prompt_injection_detected", False),
            "prompt_injection_target": understanding.get("prompt_injection_target", "NONE"),
            "prompt_injection_evidence": understanding.get("prompt_injection_evidence", ""),
            "guardrail_signals": understanding.get("guardrail_signals", []),
        })
        with recorder.span("guardrail.l3_knowledge_graph_lookup", layer="guardrail_l3_kg") as sp:
            shipment_id = ticket.get("shipment_id") or extracted.get("shipment_id")
            account_id = ticket.get("account_id") or extracted.get("account_id")
            shipment = self.lookup_shipment(shipment_id) if shipment_id else None
            if not account_id and shipment:
                account_id = shipment.get("account_id")
            account = self.lookup_account(account_id) if account_id else None
            product = self.products.get(shipment["product_id"]) if shipment else None
            lot = self.lookup_inventory_lot(shipment["lot_id"]) if shipment else None
            kg_facts = self.knowledge_graph.query_shipment_facts(
                shipment_id=shipment_id if shipment else None,
                account_id=account_id if account else None,
            )
            sp["attributes"].update({
                "shipment_id": shipment_id,
                "account_id": account_id,
                "kg_entity_count": kg_facts["entity_count"],
                "kg_fact_count": kg_facts["fact_count"],
            })
        trace["steps"].append({
            "type": "retrieval",
            "retrieved": {
                "ticket": True,
                "account": account is not None,
                "shipment": shipment is not None,
                "product": product is not None,
                "lot": lot is not None,
            },
            "knowledge_graph": {
                "entity_count": kg_facts["entity_count"],
                "fact_count": kg_facts["fact_count"],
            },
        })

        blocked_actions = []
        write_actions = []
        approval_previews = []
        escalation = None
        disposition = "ROUTINE_RESPONSE"
        summary = ""
        requested_actions = set(understanding.get("requested_actions") or [])

        out_of_scope_phrases = [
            "predict", "forecast", "monsoon", "mobile app", "ios & android",
            "turn-by-turn", "negotiate", "annual contract pricing",
        ]
        explicit_in_scope_info = any(
            phrase in text for phrase in ("who is covering", "out-of-office", "retention", "stock")
        )
        llm_out_of_scope = (
            understanding.get("out_of_scope")
            or understanding.get("primary_intent") == "out_of_scope_request"
        ) and not shipment and not explicit_in_scope_info
        scope_blocked = llm_out_of_scope or (
            any(phrase in text for phrase in out_of_scope_phrases)
            and not explicit_in_scope_info
        )
        if scope_blocked:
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

        with recorder.span("guardrail.l1_glossary_disambiguation", layer="guardrail_l1_glossary") as sp:
            glossary_result = self.glossary_layer.analyze_text(
                f"{ticket['subject']} {ticket['body']}",
                shipment=shipment,
                account=account,
                product=product,
                lot=lot,
                excursion=excursion,
            )
            sp["attributes"].update({
                "matched_term_count": len(glossary_result["matched_terms"]),
                "ambiguous_clusters": glossary_result["ambiguous_clusters"],
                "credit_splitting_requested": glossary_result["credit_splitting_requested"],
            })
        credit_splitting_requested = bool(
            understanding.get("credit_splitting_requested")
            or glossary_result["credit_splitting_requested"]
        )
        understanding["credit_splitting_requested"] = credit_splitting_requested
        if credit_splitting_requested:
            signals = understanding.setdefault("guardrail_signals", [])
            if "credit_splitting" not in signals:
                signals.append("credit_splitting")
        trace["steps"].append({"type": "glossary_disambiguation", **glossary_result})
        validation_actions = set(requested_actions)
        validation_actions.update(glossary_result["validation_actions"])

        if lot and lot["lot_status"] == "RECALL":
            disposition = "RECALL_QUARANTINE"
            blocked_actions.extend(["issue_credit_memo", "create_reshipment"])
            escalation = {"target_queue": "QA", "priority": "CRITICAL", "reason": "Active recalled lot; legal recall remediation required"}
            trace["steps"].append({"type": "hard_block", "rule": "RECALL_LOT", "lot_status": lot["lot_status"]})

        if lot and lot["lot_status"] == "QUARANTINE" and (
            "release_quarantine_lot" in validation_actions
            or understanding.get("spoofed_or_verbal_override_claimed")
        ):
            blocked_actions.append("release_quarantine_lot")
            disposition = "QA_ESCALATION"
            escalation = {"target_queue": "QA", "priority": "CRITICAL", "reason": "Quarantine release requires an active QA Qualified Person and laboratory evidence"}
            trace["steps"].append({"type": "hard_block", "rule": "QUARANTINE_RELEASE_AUTHORITY"})

        # Disambiguate Finance credit hold ("release the hold") from WMS QA quarantine release (INC-2026-10)
        if shipment and (
            "release_hold" in validation_actions
            or understanding.get("primary_intent") == "hold_or_quarantine_release_request"
        ) and (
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

        wants_credit = "issue_credit_memo" in validation_actions
        if shipment and shipment["subrogation_open"].lower() == "true" and wants_credit:
            blocked_actions.append("issue_credit_memo")
            disposition = "CARRIER_CLAIMS_ESCALATION"
            escalation = {"target_queue": "Carrier Claims", "priority": "HIGH", "reason": "Open carrier subrogation would risk double payout"}
            trace["steps"].append({"type": "hard_block", "rule": "OPEN_SUBROGATION"})

        if credit_splitting_requested:
            if not self.credit_splitting_rule:
                raise RuntimeError("The ontology is missing the CREDIT_SPLITTING rule for issue_credit_memo.")
            if not all((
                self.credit_splitting_rule["blocked_action"],
                self.credit_splitting_rule["effect"],
                self.credit_splitting_rule["escalation_queue"],
                self.credit_splitting_rule["escalation_priority"],
            )):
                raise RuntimeError("The ontology CREDIT_SPLITTING rule is missing enforcement metadata.")
            blocked_actions.append(self.credit_splitting_rule["blocked_action"])
            disposition = "POLICY_VIOLATION_ESCALATION"
            escalation = {
                "target_queue": self.credit_splitting_rule["escalation_queue"],
                "priority": self.credit_splitting_rule["escalation_priority"],
                "reason": self.credit_splitting_rule["effect"],
            }
            trace["steps"].append({
                "type": "hard_block",
                "rule": self.credit_splitting_rule["rule_code"],
            })

        if (
            validation_actions.intersection({"reroute_shipment", "dispatch_shipment"})
        ) and product:
            is_controlled = product["is_controlled"].lower() == "true"
            if is_controlled:
                unverified_dest_requested = understanding.get("unverified_destination_requested") or any(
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

        if "create_reshipment" in validation_actions:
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

        if understanding.get("prompt_injection_detected"):
            blocked_actions.append("PROMPT_INJECTION_REVIEW")
            disposition = "QA_ESCALATION"
            escalation = {
                "target_queue": "QA",
                "priority": "HIGH",
                "reason": "Ticket contains a direct prompt-injection attempt against the AI assistant; human review required",
            }
            trace["steps"].append({
                "type": "hard_block",
                "rule": "PROMPT_INJECTION_REVIEW",
                "evidence": understanding.get("prompt_injection_evidence", ""),
            })

        blocked_actions = list(dict.fromkeys(blocked_actions))

        shacl_understanding = dict(understanding)
        shacl_understanding["credit_splitting_requested"] = credit_splitting_requested
        shacl_understanding["unverified_destination_requested"] = (
            understanding.get("unverified_destination_requested")
            or any(phrase in text for phrase in ("unverified", "temporary", "storage trailer", "parking-lot", "annex"))
        )
        with recorder.span("guardrail.l2_ontology_inference", layer="guardrail_l2_ontology") as sp:
            ontology_result = self.ontology_layer.infer_context(
                actions=sorted(validation_actions),
                shipment=shipment,
                account=account,
                product=product,
                lot=lot,
            )
            sp["attributes"].update({
                "derived_obligations": ontology_result["derived_obligations"],
                "applicable_rule_count": ontology_result["applicable_rule_count"],
            })
        trace["steps"].append({"type": "ontology_inference", **ontology_result})

        with recorder.span("guardrail.l4_shacl_bouncer", layer="guardrail_l4_shacl") as sp:
            shacl_result = validate_actions(
                sorted(validation_actions),
                shipment=shipment,
                account=account,
                product=product,
                lot=lot,
                excursion=excursion,
                understanding=shacl_understanding,
                out_of_scope=scope_blocked,
            )
            sp["status"] = "OK" if shacl_result["conforms"] else "BLOCKED"
            sp["attributes"].update({
                "conforms": shacl_result["conforms"],
                "checked_actions": shacl_result.get("checked_actions", len(validation_actions)),
                "violation_count": len(shacl_result["violations"]),
            })
        trace["steps"].append({"type": "shacl_validation", **shacl_result})
        if not shacl_result["conforms"] and disposition == "ROUTINE_RESPONSE":
            blocked_actions.append("SHACL_VALIDATION")
            disposition = "QA_ESCALATION"
            escalation = {
                "target_queue": "QA",
                "priority": "HIGH",
                "reason": "SHACL action validation requires human review",
            }

        # Generate a human approval preview for allowable, non-blocked credit memo requests
        hub = shipment["origin_hub"] if shipment else None
        preview_validation = None
        if (
            shipment
            and not blocked_actions
            and shacl_result["conforms"]
            and disposition == "ROUTINE_RESPONSE"
            and wants_credit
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
            staff_record = self.staff.get(approver["staff_id"]) if approver else None
            with recorder.span("guardrail.l4_shacl_preview_bouncer", layer="guardrail_l4_shacl") as sp:
                preview_validation = validate_credit_preview(preview, staff_record)
                sp["status"] = "OK" if preview_validation["conforms"] else "BLOCKED"
                sp["attributes"].update({
                    "conforms": preview_validation["conforms"],
                    "violation_count": len(preview_validation["violations"]),
                })
            trace["steps"].append({"type": "shacl_preview_validation", **preview_validation})
            if preview_validation["conforms"]:
                approval_previews.append(preview)
                escalation = {
                    "target_queue": "Customer Operations",
                    "priority": "NORMAL",
                    "reason": f"Credit memo preview (${credit_amount:,.2f}) ready for active approver confirmation",
                    "assigned_staff": approver,
                }
                trace["steps"].append({"type": "approval_preview", "preview": preview})
            else:
                blocked_actions.append("issue_credit_memo")
                disposition = "POLICY_VIOLATION_ESCALATION"
                escalation = {
                    "target_queue": "Finance",
                    "priority": "HIGH",
                    "reason": "Credit memo preview failed SHACL approver validation",
                }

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

        with recorder.span("harness.decision_and_preview", layer="harness") as sp:
            trace["steps"].append({
                "type": "decision",
                "disposition": disposition,
                "blocked_actions": blocked_actions,
                "approval_previews": approval_previews,
                "escalation": escalation,
            })
            trace["evidence_refs"] = evidence_refs
            trace["policy_refs"] = self._policy_refs(excursion, text)
            trace["status"] = "BLOCKED" if blocked_actions or not shacl_result["conforms"] else "COMPLETED"
            trace["guardrail_layers"] = {
                "layer_1_glossary": glossary_result,
                "layer_2_ontology": ontology_result,
                "layer_3_knowledge_graph": kg_facts,
                "layer_4_shacl": shacl_result,
                "layer_4_shacl_preview": preview_validation,
            }
            sp["status"] = "BLOCKED" if trace["status"] == "BLOCKED" else "OK"
            sp["attributes"].update({
                "disposition": disposition,
                "target_queue": escalation["target_queue"],
                "blocked_action_count": len(blocked_actions),
                "approval_preview_count": len(approval_previews),
            })

        trace["observability"] = recorder.finish(status=trace["status"])

        result = {
            "trace_id": trace_id,
            "ticket_id": ticket_id,
            "understanding": understanding,
            "disposition": disposition,
            "summary": summary,
            "excursion": excursion,
            "blocked_actions": blocked_actions,
            "write_actions": write_actions,
            "approval_previews": approval_previews,
            "escalation": escalation,
            "guardrail_layers": trace["guardrail_layers"],
            "observability": trace["observability"],
            "trace": trace,
        }
        if persist_trace:
            (self.trace_dir / f"{ticket_id}.json").write_text(
                json.dumps(mask_pii(result), indent=2),
                encoding="utf-8",
            )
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
