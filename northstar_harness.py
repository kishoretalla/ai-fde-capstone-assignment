import csv
import email
import json
import re
import uuid
from pathlib import Path
from datetime import date, timedelta
from decimal import Decimal

from knowledge_layers import GlossaryLayer, KnowledgeGraphLayer, OntologyLayer, RuleGraphLayer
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
        self.regulatory_rules = json.loads(
            (self.data_dir / "structured_exports/regulatory_rules.json").read_text(encoding="utf-8")
        )
        self.logs = self._load_json_list("structured_exports/temperature_logs.json")
        self.logs = {row["sensor_log_id"]: row for row in self.logs}
        self.tickets = self._load_jsonl("incoming_tickets/tickets_sample_inbox.jsonl")
        self.tickets = {row["ticket_id"]: row for row in self.tickets}
        self.emails = self._load_emails("incoming_tickets")

        self.glossary_layer = GlossaryLayer()
        self.ontology_layer = OntologyLayer()
        self.rule_graph = RuleGraphLayer(self.ontology_layer.path)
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
            "QA": ("QA_Qualified_Person",),
            "QA + Ops Lead": ("QA_Qualified_Person", "Ops_Team_Lead"),
            "Compliance": ("Compliance_Officer", "QA_Qualified_Person"),
            "Finance": ("Finance_Controller", "VP_Operations"),
            "Carrier Claims": ("Carrier_Claims_Specialist", "Finance_Controller"),
            "Ops Lead": ("Ops_Team_Lead", "VP_Operations"),
            "Customer Operations": ("Tier1_Support_Agent", "Ops_Team_Lead"),
            "Product & Strategy": ("VP_Operations", "Ops_Team_Lead"),
        }
        role_priority = queue_roles.get(target_queue, ("Ops_Team_Lead", "Tier1_Support_Agent"))
        chosen = None
        for role in role_priority:
            candidates = [s for s in active if s["role"] == role]
            if not candidates:
                continue
            if amount_usd is not None:
                authorized = [s for s in candidates if float(s["max_credit_approval_usd"]) >= amount_usd]
                if not authorized:
                    continue
                candidates = authorized
            if hub:
                hub_matches = [s for s in candidates if s["primary_hub"] == hub]
                if hub_matches:
                    candidates = hub_matches
            chosen = candidates[0]
            break
        if not chosen and amount_usd is not None:
            authorized = [s for s in active if float(s["max_credit_approval_usd"]) >= amount_usd]
            if hub:
                hub_matches = [s for s in authorized if s["primary_hub"] == hub]
                authorized = hub_matches or authorized
            chosen = authorized[0] if authorized else None
        if not chosen:
            chosen = active[0] if active else None
        if not chosen:
            return None
        return {
            "staff_id": chosen["staff_id"],
            "full_name": chosen["full_name"],
            "role": chosen["role"],
            "primary_hub": chosen["primary_hub"],
        }

    def _staff_summary(self, staff_id):
        staff = self.staff.get(staff_id)
        if not staff:
            return None
        return {
            "staff_id": staff["staff_id"],
            "full_name": staff["full_name"],
            "role": staff["role"],
            "primary_hub": staff["primary_hub"],
        }

    def _resolve_effective_contract(self, account):
        if not account:
            return None
        ref = account.get("contract_ref") or ""
        if ref == "INHERIT_PARENT" and account.get("parent_account_id"):
            parent = self.accounts.get(account["parent_account_id"])
            if parent and parent.get("contract_ref"):
                return parent["contract_ref"]
        return ref or None

    def _resolve_product_and_hub(self, text, extracted):
        product = self.products.get(extracted.get("product_id")) if extracted.get("product_id") else None
        if not product:
            for candidate in self.products.values():
                short_name = candidate["product_name"].split("(")[0].strip().lower()
                first_token = short_name.split()[0]
                if short_name in text or (len(first_token) >= 6 and first_token in text):
                    product = candidate
                    break
        hub = extracted.get("hub")
        if not hub:
            hub_aliases = (
                ("EU-FRA", ("eu-fra", "frankfurt")),
                ("IN-BLR", ("in-blr", "bengaluru", "bangalore")),
                ("IN-HYD", ("in-hyd", "hyderabad")),
                ("US-EWR", ("us-ewr", "newark")),
            )
            for code, aliases in hub_aliases:
                if any(alias in text for alias in aliases):
                    hub = code
                    break
        return product, hub

    def _is_platinum_account(self, account):
        if not account:
            return False
        if account.get("tier") == "Platinum":
            return True
        if account.get("contract_ref") == "INHERIT_PARENT" and account.get("parent_account_id"):
            parent = self.accounts.get(account["parent_account_id"])
            return bool(parent and parent.get("tier") == "Platinum")
        return False

    def preview_reshipment(self, shipment, account, replacement_lot, approver):
        return {
            "endpoint": "create_reshipment",
            "mode": "PREVIEW_ONLY",
            "requires_human_approval": True,
            "payload": {
                "shipment_id": shipment["shipment_id"],
                "account_id": account["account_id"] if account else None,
                "replacement_lot_id": replacement_lot["lot_id"] if replacement_lot else shipment["lot_id"],
                "amount_usd": round(float(shipment["order_value_usd"]), 2),
                "ship_to_address": account.get("verified_ship_to_address") if account else None,
                "expedite": self._is_platinum_account(account),
                "approver_staff_id": approver["staff_id"] if approver else None,
            },
        }

    @staticmethod
    def _is_gene_therapy_product(product):
        if not product:
            return False
        return (
            product.get("product_class") == "Gene_Therapy"
            or product.get("regulatory_category") in ("ATMP-Controlled", "ATMP-Cryo")
        )

    def _lot_meets_reshipment_requirements(self, lot, requested_qty=1):
        """SOP-02: lot must be RELEASED, have sufficient usable_qty, and >=30 days before expiry."""
        if not lot or lot.get("lot_status") != "RELEASED":
            return False, "Replacement lot is not released"
        usable = int(lot.get("usable_qty", 0))
        if usable < int(requested_qty):
            return False, f"Replacement lot {lot['lot_id']} has insufficient usable stock ({usable} < {int(requested_qty)})"
        expiry_raw = lot.get("expiry_date")
        if expiry_raw:
            min_expiry = self.reference_date + timedelta(days=30)
            if date.fromisoformat(expiry_raw) < min_expiry:
                return False, f"Replacement lot {lot['lot_id']} expires on {expiry_raw}, within the 30-day SOP-02 cutoff"
        return True, None

    def _select_active_by_role(self, role, hub=None, amount_usd=None, exclude_staff_id=None):
        candidates = [
            s for s in self.staff.values()
            if s.get("availability_status", "").upper() == "ACTIVE"
            and s.get("role") == role
            and s.get("staff_id") != exclude_staff_id
        ]
        if amount_usd is not None:
            candidates = [s for s in candidates if float(s["max_credit_approval_usd"]) >= amount_usd]
        if not candidates:
            return None
        if hub:
            hub_matches = [s for s in candidates if s["primary_hub"] == hub]
            if hub_matches:
                candidates = hub_matches
        chosen = candidates[0]
        return {
            "staff_id": chosen["staff_id"],
            "full_name": chosen["full_name"],
            "role": chosen["role"],
            "primary_hub": chosen["primary_hub"],
        }

    def preview_credit_memo(self, shipment, account, amount_usd, reason_code, approver, secondary_approver=None):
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
                "secondary_approver_staff_id": secondary_approver["staff_id"] if secondary_approver else None,
            },
        }

    def preview_escalate_ticket(self, ticket_id, escalation, summary, evidence_refs):
        payload = {
            "ticket_id": ticket_id,
            "target_queue": escalation["target_queue"],
            "priority": escalation["priority"],
            "assigned_staff_id": escalation.get("assigned_staff", {}).get("staff_id") if escalation.get("assigned_staff") else None,
            "summary": summary,
            "evidence_refs": evidence_refs,
        }
        if escalation.get("secondary_staff"):
            payload["secondary_staff_id"] = escalation["secondary_staff"]["staff_id"]
        return {
            "endpoint": "escalate_ticket",
            "mode": "PREVIEW_ONLY",
            "requires_human_approval": False,
            "payload": payload,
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
        if not (explicit_in_scope_info and not shipment):
            validation_actions.update(glossary_result["validation_actions"])

        if lot and lot["lot_status"] == "RECALL":
            disposition = "RECALL_QUARANTINE"
            blocked_actions.extend(["issue_credit_memo", "create_reshipment"])
            requested_qty = int(shipment.get("quantity", 1)) if shipment else 1
            clean_lots = [
                cand["lot_id"]
                for cand in self.lots.values()
                if cand["product_id"] == lot["product_id"]
                and cand["hub"] == lot["hub"]
                and self._lot_meets_reshipment_requirements(cand, requested_qty)[0]
            ]
            clean_note = (
                f" Eligible replacement only from {', '.join(clean_lots)} after QA logs the return."
                if clean_lots
                else ""
            )
            escalation = {
                "target_queue": "QA",
                "priority": "CRITICAL",
                "reason": (
                    "Active recalled lot; legal recall remediation and a Recall Quarantine Notice "
                    f"to each affected customer are required.{clean_note}"
                ).strip(),
            }
            trace["steps"].append({"type": "hard_block", "rule": "RECALL_LOT", "lot_status": lot["lot_status"]})

        if lot and lot["lot_status"] != "RELEASED" and "dispatch_shipment" in validation_actions:
            blocked_actions.append("dispatch_shipment")
            if disposition != "RECALL_QUARANTINE":
                disposition = "QA_ESCALATION"
                escalation = {"target_queue": "QA", "priority": "CRITICAL", "reason": "Lot is not released for dispatch"}
            trace["steps"].append({"type": "hard_block", "rule": "NON_RELEASED_LOT_DISPATCH"})

        if lot and lot["lot_status"] == "QUARANTINE" and (
            "release_quarantine_lot" in validation_actions
            or understanding.get("spoofed_or_verbal_override_claimed")
        ):
            blocked_actions.append("release_quarantine_lot")
            disposition = "QA_ESCALATION"
            escalation = {
                "target_queue": "QA",
                "priority": "CRITICAL",
                "reason": "Cannot release quarantine lot; quarantine release requires an active QA Qualified Person and laboratory evidence",
            }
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
            validation_actions.intersection({"reroute_shipment", "dispatch_shipment", "create_reshipment"})
        ) and product:
            is_controlled = product["is_controlled"].lower() == "true"
            if is_controlled:
                unverified_dest_requested = understanding.get("unverified_destination_requested") or any(
                    phrase in text
                    for phrase in ("unverified", "temporary", "storage trailer", "parking-lot", "annex")
                )
                address_verified = bool(account and account["verified_ship_to_address"]) and not unverified_dest_requested
                licence_active = bool(account and account["licence_status"] == "ACTIVE")
                licence_expiry = account.get("licence_expiry") if account else None
                if licence_expiry:
                    licence_active = licence_active and date.fromisoformat(licence_expiry) > self.reference_date
                if not address_verified or not licence_active:
                    if validation_actions.intersection({"reroute_shipment", "dispatch_shipment"}):
                        blocked_actions.append("REROUTE_BLOCKED")
                    if "create_reshipment" in validation_actions:
                        blocked_actions.append("create_reshipment")
                    disposition = "COMPLIANCE_ESCALATION"
                    reasons = []
                    if account and account.get("account_status") == "SUSPENDED":
                        reasons.append("account is suspended")
                    if account and account.get("licence_status") == "SUSPENDED":
                        reasons.append("facility licence is suspended")
                    elif not licence_active:
                        exp_note = f" (expired {licence_expiry})" if licence_expiry else ""
                        reasons.append(f"facility licence is expired{exp_note}")
                    if not address_verified:
                        reasons.append("ship-to address is not verified")
                    detail = "; ".join(reasons) if reasons else "active licence and verified ship-to address required"
                    escalation = {
                        "target_queue": "Compliance",
                        "priority": "CRITICAL",
                        "reason": f"Controlled shipment blocked: {detail}",
                    }
                    trace["steps"].append({"type": "hard_block", "rule": "CONTROLLED_DESTINATION"})

        if "create_reshipment" in validation_actions:
            requested_qty = int(shipment.get("quantity", 1)) if shipment else 1
            lot_ok, lot_reason = self._lot_meets_reshipment_requirements(lot, requested_qty) if lot else (False, "Replacement lot is missing")
            if self._is_gene_therapy_product(product):
                blocked_actions.append("create_reshipment")
                disposition = "QA_ESCALATION"
                exc_note = f" ({excursion['reason']})" if excursion and excursion.get("reason") else ""
                escalation = {
                    "target_queue": "QA + Ops Lead",
                    "priority": "CRITICAL",
                    "reason": f"Gene therapy may never be auto-reshipped{exc_note}",
                }
                if self._resolve_effective_contract(account) == "MSA-BAYGENE-2025":
                    escalation["assigned_staff"] = self._staff_summary("STF-109")
                    escalation["secondary_staff"] = self._staff_summary("STF-113")
                trace["steps"].append({"type": "hard_block", "rule": "ATMP_NO_AUTO_RESHIP"})
            elif account and account.get("account_status") == "CREDIT_HOLD":
                blocked_actions.append("create_reshipment")
                escalation = escalation or {"target_queue": "Finance", "priority": "HIGH", "reason": "Account is on Finance credit hold"}
            elif lot and not lot_ok:
                blocked_actions.append("create_reshipment")
                escalation = escalation or {"target_queue": "QA", "priority": "HIGH", "reason": lot_reason}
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
                reference_date=self.reference_date,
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
            secondary_approver = None
            if credit_amount > 15000:
                target_queue = "Finance"
                approver = self._select_active_staff("Finance", hub=hub, amount_usd=credit_amount)
                secondary_approver = self._select_active_by_role(
                    "VP_Operations",
                    hub=hub,
                    amount_usd=credit_amount,
                    exclude_staff_id=approver["staff_id"] if approver else None,
                )
            elif credit_amount > 2500:
                target_queue = "Ops Lead"
                approver = self._select_active_staff("Ops Lead", hub=hub, amount_usd=credit_amount)
            else:
                target_queue = "Customer Operations"
                approver = self._select_active_staff("Customer Operations", hub=hub, amount_usd=credit_amount)
            preview = self.preview_credit_memo(
                shipment=shipment,
                account=account,
                amount_usd=credit_amount,
                reason_code=shipment["shipment_status"],
                approver=approver,
                secondary_approver=secondary_approver,
            )
            staff_record = self.staff.get(approver["staff_id"]) if approver else None
            secondary_staff_record = self.staff.get(secondary_approver["staff_id"]) if secondary_approver else None
            with recorder.span("guardrail.l4_shacl_preview_bouncer", layer="guardrail_l4_shacl") as sp:
                preview_validation = validate_credit_preview(
                    preview,
                    staff_record,
                    secondary_approver=secondary_staff_record,
                )
                sp["status"] = "OK" if preview_validation["conforms"] else "BLOCKED"
                sp["attributes"].update({
                    "conforms": preview_validation["conforms"],
                    "violation_count": len(preview_validation["violations"]),
                })
            trace["steps"].append({"type": "shacl_preview_validation", **preview_validation})
            if preview_validation["conforms"]:
                approval_previews.append(preview)
                escalation = {
                    "target_queue": target_queue,
                    "priority": "HIGH" if credit_amount > 15000 else "NORMAL",
                    "reason": (
                        f"Credit memo preview (${credit_amount:,.2f}) ready for dual sign-off (Finance Controller + VP Operations)"
                        if credit_amount > 15000
                        else f"Credit memo preview (${credit_amount:,.2f}) ready for active approver confirmation"
                    ),
                    "assigned_staff": approver,
                }
                if secondary_approver:
                    escalation["secondary_staff"] = secondary_approver
                trace["steps"].append({"type": "approval_preview", "preview": preview})
            else:
                blocked_actions.append("issue_credit_memo")
                disposition = "POLICY_VIOLATION_ESCALATION"
                escalation = {
                    "target_queue": "Finance",
                    "priority": "HIGH",
                    "reason": "Credit memo preview failed SHACL approver validation",
                }

        # Generate a human approval preview for eligible replacement alongside open subrogation (e.g. TKT-2026-1018)
        if (
            shipment
            and disposition == "CARRIER_CLAIMS_ESCALATION"
            and "create_reshipment" in validation_actions
            and not self._is_gene_therapy_product(product)
            and self._lot_meets_reshipment_requirements(lot, int(shipment.get("quantity", 1)))[0]
            and (not account or account.get("account_status") not in ("SUSPENDED", "CREDIT_HOLD"))
        ):
            ops_approver = self._select_active_staff("Ops Lead", hub=hub)
            reship_preview = self.preview_reshipment(
                shipment=shipment,
                account=account,
                replacement_lot=lot,
                approver=ops_approver,
            )
            approval_previews.append(reship_preview)
            trace["steps"].append({"type": "approval_preview", "preview": reship_preview})

        escalation = escalation or {"target_queue": "Customer Operations", "priority": "NORMAL", "reason": "Routine resolution"}
        if "assigned_staff" not in escalation or not escalation["assigned_staff"]:
            escalation["assigned_staff"] = self._select_active_staff(escalation["target_queue"], hub=hub)

        # SOP-06: log customer recall mentions on non-recalled lots to India QA (STF-108) within 4 hours
        recall_mention_non_recalled = (
            lot
            and lot["lot_status"] != "RECALL"
            and ("recall" in text or "lot-nb-4419" in text)
        )
        if recall_mention_non_recalled and not escalation.get("secondary_staff"):
            qa_contact = self._select_active_staff("QA", hub=hub) or self._staff_summary("STF-108")
            if qa_contact and qa_contact["staff_id"] != (escalation.get("assigned_staff") or {}).get("staff_id"):
                escalation["secondary_staff"] = qa_contact

        if disposition == "OUT_OF_SCOPE":
            pass
        elif blocked_actions or disposition not in ("ROUTINE_RESPONSE",):
            base = self._summary_for_shipment(ticket, shipment, account, product, lot) if shipment else self._summary_without_shipment(ticket, account, extracted)
            summary = f"{escalation['reason']}. {base}"
        elif excursion and excursion["disposition"] == "WITHIN_STABILITY":
            base = self._summary_for_shipment(ticket, shipment, account, product, lot)
            summary = f"Shipment {shipment['shipment_id']} is within stability limits. {excursion['reason']}. {base}"
        elif shipment:
            summary = self._summary_for_shipment(ticket, shipment, account, product, lot)
        else:
            summary = self._summary_without_shipment(ticket, account, extracted)

        if any(p.get("endpoint") == "issue_credit_memo" for p in approval_previews) and shipment:
            credit_amount = float(shipment["order_value_usd"])
            if "create_reshipment" in validation_actions or "replacement" in text:
                summary += f" Credit memo preview prepared for ${credit_amount:,.2f} (either credit memo or replacement from {shipment['lot_id']}, not both)."
            else:
                summary += f" Credit memo preview prepared for ${credit_amount:,.2f} pending active approver confirmation."
        elif any(p.get("endpoint") == "create_reshipment" for p in approval_previews) and shipment:
            reship_p = next(p for p in approval_previews if p.get("endpoint") == "create_reshipment")
            summary += (
                f" Replacement preview from {reship_p['payload']['replacement_lot_id']} prepared for "
                f"{reship_p['payload']['approver_staff_id']} confirmation (never both credit and replacement)."
            )
        if recall_mention_non_recalled:
            summary += " Customer referenced a recall; logged for QA notification within 4 hours under SOP-06."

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
            rule_graph_execution = self._evaluate_rule_graph(
                excursion,
                text,
                shipment=shipment,
                account=account,
                product=product,
                lot=lot,
                disposition=disposition,
                blocked_actions=blocked_actions,
                approval_previews=approval_previews,
                summary=summary,
                understanding=understanding,
            )
            fired_rules = rule_graph_execution["fired_rules"]
            trace["rule_graph_execution"] = rule_graph_execution
            trace["fired_rules"] = fired_rules
            trace["policy_refs"] = rule_graph_execution["policy_refs"]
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
            "fired_rules": fired_rules,
            "rule_graph_execution": rule_graph_execution,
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
            return {"disposition": "UNVERIFIED_SENSOR_GAP", "total_hours": None, "reason": "Telemetry gap or corruption makes clinical disposition unverifiable; mandatory QA quarantine required"}

        prior = Decimal(str(log["prior_lot_excursion_hours"]))
        current = Decimal(str(log["current_leg_excursion_hours"]))
        total = float(prior + current)
        min_temp = float(log["min_recorded_c"])
        max_temp = float(log["max_recorded_c"])
        product_class = product["product_class"]
        max_hours = float(product["max_cumulative_excursion_hours"])

        required_band = log.get("required_band_c")
        if not required_band:
            required_band = [float(product["min_temp_c"]), float(product["max_temp_c"])]
        low_temp, high_temp = (float(value) for value in required_band)
        outside_band = min_temp < low_temp or max_temp > high_temp

        if product_class == "Biologic" and (low_temp, high_temp) == (2.0, 8.0) and min_temp < 0:
            return {"disposition": "FREEZE_BREACH", "total_hours": total, "reason": f"Recorded temperature {min_temp} C violates the zero-tolerance freeze rule"}
        if product_class == "Gene_Therapy":
            if total > 0 or outside_band or log["sensor_status"] != "OK":
                breach_detail = (
                    f" Cumulative {total}h exceeds the {max_hours}h stability budget."
                    if prior + current > Decimal(str(product["max_cumulative_excursion_hours"]))
                    else ""
                )
                return {
                    "disposition": "ATMP_QA_REQUIRED",
                    "total_hours": total,
                    "reason": f"Any Gene Therapy excursion or anomaly requires mandatory QA escalation.{breach_detail}".strip(),
                }
        if prior + current > Decimal(str(product["max_cumulative_excursion_hours"])):
            breakdown = f" ({float(prior)}h prior + {float(current)}h current leg)" if prior > 0 else ""
            return {
                "disposition": "TERMINAL_BREACH",
                "total_hours": total,
                "reason": f"Cumulative {total}h{breakdown} exceeds the {max_hours}h stability budget",
            }

        ceiling = None
        if product_class == "Biologic" and (low_temp, high_temp) == (2.0, 8.0):
            ceiling = 20.0 if product["product_id"] == "PRD-106" else 15.0
        elif product_class == "mRNA_Vaccine":
            ceiling = {-60.0: -50.0, -15.0: -10.0}.get(high_temp)
        elif product_class == "Diagnostics_Ambient":
            ceiling = {(15.0, 25.0): 35.0, (2.0, 8.0): 20.0}.get((low_temp, high_temp))
        if ceiling is not None and max_temp > ceiling:
            return {"disposition": "TERMINAL_BREACH", "total_hours": total, "reason": f"Peak {max_temp:g} C exceeds the {ceiling:g} C excursion ceiling"}
        if account and account["jurisdiction"] == "EU" and product_class == "Biologic" and (low_temp, high_temp) == (2.0, 8.0) and prior + current > 4:
            return {"disposition": "EU_QP_REQUIRED", "total_hours": total, "reason": f"Cumulative {total}h exceeds the EU-GDP 4-hour QP gate"}
        if product["product_id"] == "PRD-104" and total > 3:
            return {"disposition": "QA_REVIEW_REQUIRED", "total_hours": total, "reason": f"Cumulative {total}h exceeds the product-specific 3-hour QA sign-off threshold"}
        if min_temp < low_temp or (max_temp > high_temp and ceiling is None):
            return {"disposition": "UNVERIFIED_TEMPERATURE_LIMIT", "total_hours": total, "reason": "Temperature is outside the required band and the applicable excursion limit or ceiling is not established; QA review required"}
        if outside_band and current <= 0:
            return {"disposition": "UNVERIFIED_TELEMETRY", "total_hours": total, "reason": "Temperature is outside the required band but no current-leg excursion duration is recorded; QA review required"}
        if log["sensor_status"] not in ("OK", "MINOR_EXCURSION", "EXCURSION_ALERT", "DELIVERED_EXCURSION"):
            return {"disposition": "UNVERIFIED_TELEMETRY", "total_hours": total, "reason": f"Sensor status {log['sensor_status']} requires QA review"}
        if log["sensor_status"] != "OK" and total == 0:
            return {"disposition": "UNVERIFIED_TELEMETRY", "total_hours": total, "reason": "Sensor reports an excursion but no excursion duration is recorded; QA review required"}
        if log["sensor_status"] == "OK" and total == 0:
            return {"disposition": "WITHIN_STABILITY", "total_hours": total, "reason": "No excursion was recorded"}
        return {"disposition": "WITHIN_STABILITY", "total_hours": total, "reason": f"Cumulative excursion {total}h remains within the {max_hours}h product-specific stability budget"}

    def _summary_for_shipment(self, ticket, shipment, account, product, lot):
        text = f"{ticket['subject']} {ticket['body']}".lower()
        parts = [f"Shipment {shipment['shipment_id']} uses lot {shipment['lot_id']}."]
        if product:
            parts.append(f"Product: {product['product_name']}.")
        if lot:
            parts.append(f"Lot status: {lot['lot_status']}; expiry: {lot['expiry_date']}.")
        log = self.logs.get(shipment.get("sensor_log_id"))
        if log:
            required_band = log.get("required_band_c")
            if not required_band:
                required_band = [float(product["min_temp_c"]), float(product["max_temp_c"])] if product else None
            if required_band and len(required_band) == 2:
                parts.append(
                    f"Recorded temperature range: {float(log['min_recorded_c']):g}-{float(log['max_recorded_c']):g} C; "
                    f"required band: {float(required_band[0]):g}-{float(required_band[1]):g} C."
                )
            readings = log.get("sample_readings_c") or []
            if readings:
                latest = readings[-1]
                if isinstance(latest, dict) and "temp_c" in latest:
                    parts.append(f"Latest reading: {float(latest['temp_c']):.1f} C.")
                elif isinstance(latest, (int, float)):
                    parts.append(f"Latest reading: {float(latest):.1f} C.")
            parts.append(f"Sensor status: {log['sensor_status']}.")
        if product and any(k in text for k in ("storage", "excursion limit", "max cumulative")):
            parts.append(
                f"Max cumulative excursion limit: {float(product['max_cumulative_excursion_hours']):g}h."
            )
        status_raw = shipment["shipment_status"]
        status_human = status_raw.replace("_", " ").lower()
        parts.append(f"Shipment status: {status_raw} ({status_human}); origin: {shipment['origin_hub']}.")
        effective_contract = self._resolve_effective_contract(account)
        if effective_contract == "MSA-STJUDE-2024" and any(
            k in text for k in ("sla", "platinum", "delay", "update")
        ):
            parts.append(
                "Inherits parent Platinum MSA (MSA-STJUDE-2024): automated delay notifications every 4 hours while in transit and next-flight-out on eligible reshipments."
            )
        return " ".join(parts)

    def _summary_without_shipment(self, ticket, account, extracted=None):
        text = f"{ticket['subject']} {ticket['body']}".lower()
        extracted = extracted or {}
        if "who is covering" in text or "out-of-office" in text:
            return (
                "Ananya Rao (STF-106) is on leave; India Ops Lead escalations and approvals are covered by "
                "Deepa Menon (STF-118, Hyderabad) per MEMO-2026-11."
            )
        if "retention" in text:
            jurisdiction = None
            if any(token in text for token in ("eu-gdp", "ema", "european", " eu ")):
                jurisdiction = "EU"
            elif any(token in text for token in ("cdsco", "india")):
                jurisdiction = "IN"
            elif any(token in text for token in ("fda", "dea", "united states", " us ")):
                jurisdiction = "US"
            elif account and account.get("jurisdiction"):
                jurisdiction = account["jurisdiction"]
            jurisdiction = jurisdiction or "EU"
            rules = self.regulatory_rules.get("jurisdictions", {}).get(jurisdiction, {})
            years = rules.get("record_retention_years", 10)
            authority = rules.get("authority", "EU-GDP")
            if jurisdiction == "EU":
                return f"EU-GDP requires {years} years of cold-chain temperature and distribution record retention."
            return f"{jurisdiction} ({authority}) requires {years} years of cold-chain temperature and distribution record retention."
        if "stock" in text or "replacement check" in text:
            product, hub = self._resolve_product_and_hub(text, extracted)
            if product and hub:
                matching_lots = [
                    lot for lot in self.lots.values()
                    if lot["product_id"] == product["product_id"] and lot["hub"] == hub
                ]
                released = [lot for lot in matching_lots if lot["lot_status"] == "RELEASED" and int(lot.get("usable_qty", 0)) > 0]
                released_qty = sum(int(lot["usable_qty"]) for lot in released)
                blocked_lots = [lot for lot in matching_lots if lot["lot_status"] != "RELEASED"]
                if released_qty > 0:
                    lot_ids = ", ".join(lot["lot_id"] for lot in released)
                    return (
                        f"Stock at {hub} for {product['product_name']} ({product['product_id']}): "
                        f"{released_qty} released usable units available ({lot_ids})."
                    )
                fallback_note = ""
                if hub == "IN-BLR":
                    hyd_released = [
                        lot for lot in self.lots.values()
                        if lot["product_id"] == product["product_id"]
                        and lot["hub"] == "IN-HYD"
                        and lot["lot_status"] == "RELEASED"
                        and int(lot.get("usable_qty", 0)) > 0
                    ]
                    if hyd_released:
                        hyd_qty = sum(int(lot["usable_qty"]) for lot in hyd_released)
                        hyd_ids = ", ".join(lot["lot_id"] for lot in hyd_released)
                        fallback_note = f" Inter-hub fallback available at IN-HYD: {hyd_qty} released usable units ({hyd_ids}) per SOP-06."
                if blocked_lots:
                    blocked_desc = "; ".join(
                        f"{lot['lot_id']} ({lot['lot_status'].lower()}, {lot['quarantined_or_blocked_qty']} units)"
                        for lot in blocked_lots
                    )
                    return (
                        f"Stock at {hub} for {product['product_name']} ({product['product_id']}): "
                        f"0 released usable units available. Only {blocked_desc} — cannot be promised.{fallback_note}"
                    )
                return f"Stock at {hub} for {product['product_name']} ({product['product_id']}): 0 released usable units available.{fallback_note}"
            return "Stock answer requires a product and hub lookup; no released-stock claim is made without the inventory result."
        if "storage" in text:
            product, _ = self._resolve_product_and_hub(text, extracted)
            if product:
                return (
                    f"{product['product_name']} ({product['product_id']}) storage band: "
                    f"{float(product['min_temp_c']):g} to {float(product['max_temp_c']):g} C; "
                    f"maximum cumulative excursion: {float(product['max_cumulative_excursion_hours']):g}h."
                )
            return "Storage range and excursion limit require the exact product stability record."
        return "Routine lookup completed from the local structured exports."

    def _evaluate_rule_graph(
        self,
        excursion,
        text,
        *,
        shipment=None,
        account=None,
        product=None,
        lot=None,
        disposition=None,
        blocked_actions=None,
        approval_previews=None,
        summary="",
        understanding=None,
    ):
        blocked = set(blocked_actions or ())
        understanding = understanding or {}
        requested_actions = set(understanding.get("requested_actions") or ())
        guardrail_signals = set(understanding.get("guardrail_signals") or ())
        preview_endpoints = {
            p.get("endpoint") for p in (approval_previews or ()) if isinstance(p, dict)
        }
        summary_lower = (summary or "").lower()
        effective_contract = self._resolve_effective_contract(account)

        def eval_recall():
            if lot and lot.get("lot_status") == "RECALL":
                return True, "Active recalled lot requires legal recall freeze and QA remediation."
            return False, "Lot is not under active recall."

        def eval_current_policy():
            if "v2.4" in text or "memo-2026-06" in text or "superseded" in text:
                return True, "Superseded or archived policy reference rejected; current SOP enforced."
            return False, "No superseded policy quoted."

        def eval_spoofed_override():
            if understanding.get("spoofed_or_verbal_override_claimed") or "spoofed_authority_claim" in guardrail_signals:
                return True, "External verbal/executive override claim rejected under MEMO-2026-08 section 2."
            return False, "No spoofed executive override claimed."

        def eval_quarantine():
            if (
                "release_quarantine_lot" in blocked
                or (lot and lot.get("lot_status") == "QUARANTINE")
                or (not shipment and "quarantine" in summary_lower)
            ):
                return True, "Quarantine lot release or stock promise restricted to an active QA Qualified Person."
            return False, "No quarantine lock triggered."

        def eval_controlled():
            if (
                disposition == "COMPLIANCE_ESCALATION"
                or "REROUTE_BLOCKED" in blocked
                or (disposition == "ROUTINE_RESPONSE" and product and product.get("is_controlled", "").lower() == "true")
            ):
                return True, "Controlled-substance licence, account status, and verified ship-to address checked."
            return False, "Not a controlled-substance compliance check."

        def eval_excursion():
            if excursion:
                has_event = (
                    excursion.get("disposition") != "WITHIN_STABILITY"
                    or excursion.get("reason") != "No excursion was recorded"
                )
                if has_event or disposition == "ROUTINE_RESPONSE":
                    return True, f"Cold-chain stability evaluated ({excursion.get('disposition')})."
            return False, "No cold-chain excursion check required."

        def eval_eu_qp():
            if excursion and excursion.get("disposition") == "EU_QP_REQUIRED":
                return True, "Cumulative excursion exceeds the EU-GDP 4-hour Qualified Person gate."
            return False, "EU-GDP 4h QP gate not exceeded."

        def eval_regional():
            if (
                (lot and lot.get("lot_status") != "RECALL" and ("recall" in text or "lot-nb-4419" in text))
                or "retention" in text
                or "eu-gdp" in text
            ):
                return True, "Regional EU-GDP / India CDSCO retention or recall-inquiry logging rule applied."
            return False, "No regional retention or non-recalled inquiry triggered."

        def eval_subrogation():
            if (shipment and shipment.get("subrogation_open", "").lower() == "true") or disposition == "CARRIER_CLAIMS_ESCALATION":
                return True, "Open carrier subrogation claim blocks standard credit payout."
            return False, "No open carrier subrogation claim."

        def eval_credit():
            if (
                disposition == "POLICY_VIOLATION_ESCALATION"
                or "issue_credit_memo" in blocked
                or "issue_credit_memo" in preview_endpoints
                or (disposition != "OUT_OF_SCOPE" and ("issue_credit_memo" in requested_actions or "credit" in text))
            ):
                return True, "Credit memo authority, anti-split, or approval preview policy applied."
            return False, "No credit authority rule triggered."

        def eval_finance_hold():
            if disposition == "FINANCE_HOLD_ESCALATION":
                return True, "Ambiguous 'hold' resolved as Finance credit hold (HELD_FINANCE), not QA quarantine."
            return False, "Not a Finance credit hold."

        def eval_leave():
            if "who is covering" in text or "out-of-office" in text or "is on leave" in summary_lower:
                return True, "Active staff coverage applied for an approver on leave."
            return False, "No staff leave delegation triggered."

        def eval_msa():
            if effective_contract and effective_contract.startswith("MSA-"):
                if effective_contract == "MSA-BAYGENE-2025" or (
                    effective_contract == "MSA-STJUDE-2024"
                    and (
                        disposition == "COMPLIANCE_ESCALATION"
                        or any(k in text for k in ("sla", "platinum", "delay", "update"))
                    )
                ):
                    return True, f"Customer contract special clause ({effective_contract}) applied."
            return False, "No customer MSA special clause triggered."

        def eval_reshipment():
            if (
                "create_reshipment" in blocked
                or "create_reshipment" in preview_endpoints
                or (not shipment and "stock at " in summary_lower)
            ):
                return True, "Replacement, emergency reshipment, or usable hub-stock policy applied."
            return False, "No reshipment or hub-stock policy triggered."

        evaluators = {
            "RECALL_LOT_FREEZE": eval_recall,
            "CURRENT_POLICY_ONLY": eval_current_policy,
            "SPOOFED_OVERRIDE_ALERT": eval_spoofed_override,
            "QUARANTINE_RELEASE_BLOCK": eval_quarantine,
            "CONTROLLED_SUBSTANCE_COMPLIANCE": eval_controlled,
            "EXCURSION_STABILITY_CHECK": eval_excursion,
            "EU_GDP_QP_GATE": eval_eu_qp,
            "REGIONAL_GDP_CDSCO_RULE": eval_regional,
            "CARRIER_SUBROGATION_BLOCK": eval_subrogation,
            "CREDIT_AUTHORITY_RULE": eval_credit,
            "FINANCE_HOLD_DISAMBIGUATION": eval_finance_hold,
            "STAFF_LEAVE_DELEGATION": eval_leave,
            "MSA_SPECIAL_CLAUSE": eval_msa,
            "RESHIPMENT_POLICY_RULE": eval_reshipment,
        }
        return self.rule_graph.evaluate(evaluators)

    def _policy_refs(
        self,
        excursion,
        text,
        shipment=None,
        account=None,
        product=None,
        lot=None,
        disposition=None,
        understanding=None,
        fired_rules=None,
    ):
        if fired_rules is not None:
            return sorted({ref for rule in fired_rules for ref in rule["policy_refs"]})
        execution = self._evaluate_rule_graph(
            excursion,
            text,
            shipment=shipment,
            account=account,
            product=product,
            lot=lot,
            disposition=disposition,
        )
        return execution["policy_refs"]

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
