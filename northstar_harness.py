import json
import uuid
from datetime import date
from pathlib import Path

from erp_store import ERPStore, decode_email_body
from knowledge_layers import GlossaryLayer, KnowledgeGraphLayer, OntologyLayer, RuleGraphLayer
from observability import TraceRecorder, build_version_manifest, mask_pii
from policy_rules import (
    CREDIT_OPS_LEAD_MAX_USD,
    RESHIPMENT_OPS_CONFIRM_USD,
    build_evidence_refs,
    credit_tier,
    decide_from_rule_results,
    evaluate_business_rules,
    evaluate_credit_approval_plan,
    evaluate_excursion,
    evaluate_non_recalled_recall_mention,
    evaluate_rule_graph,
    evaluate_scope_rule,
    evaluate_ticket_hard_blocks,
    is_gene_therapy_product,
    is_reshipment_with_subrogation_eligible,
    lot_meets_reshipment_requirements,
    select_active_by_role,
    select_active_staff,
    staff_summary,
)
from reply_templates import (
    preview_credit_memo as build_credit_memo_preview,
    preview_escalate_ticket as build_escalate_ticket_preview,
    preview_reshipment as build_reshipment_preview,
    summary_for_shipment,
    summary_without_shipment,
)
from safe_tools import SafeToolRegistry
from shacl_guardrails import (
    ERP_AUDIT_SHAPES,
    SHAPES,
    audit_erp_exports,
    validate_actions,
    validate_credit_preview,
    verify_shacl_threshold_sync,
)
from ticket_understanding import TicketUnderstander


class NorthstarHarness:
    """Thin L5 workflow orchestrator composing ERPStore, policy_rules, reply_templates, and guardrails."""

    def __init__(
        self,
        data_dir="client_data",
        trace_dir="traces",
        use_llm=None,
        llm_provider=None,
        llm_model=None,
        llm_base_url=None,
        understander=None,
        tool_state_dir=None,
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
        self.store = ERPStore(self.data_dir)
        self.accounts = self.store.accounts
        self.products = self.store.products
        self.shipments = self.store.shipments
        self.lots = self.store.lots
        self.staff = self.store.staff
        self.regulatory_rules = self.store.regulatory_rules
        self.logs = self.store.logs
        self.tickets = self.store.tickets
        self.emails = self.store.emails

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
        self.safe_tools = SafeToolRegistry(self, state_dir=tool_state_dir)

    def audit_erp_data(self):
        """Run Week 5 L3 SHACL data audit directly over live ERP/WMS/IoT exports."""
        return audit_erp_exports(
            accounts=self.accounts,
            products=self.products,
            shipments=self.shipments,
            lots=self.lots,
            logs=self.logs,
            reference_date=self.reference_date,
        )

    def audit_policy_corpus(self):
        """Run Week 5 L2 policy corpus hygiene & cross-source conflict detection."""
        return self.store.audit_policy_corpus()

    def audit_glossary_governance(self):
        """Run Week 5 build-time glossary governance against live ERP exports & current policies."""
        return self.glossary_layer.validate_against_exports(self.data_dir)

    def find_duplicate_messages(self):
        """Detect duplicate/overlapping tickets and emails referencing the same shipment or lot."""
        return self.store.find_duplicate_messages()

    def verify_shacl_threshold_sync(self):
        """Verify action_shapes.ttl caps stay synchronized with policy_rules.py constants."""
        return verify_shacl_threshold_sync()

    def kg_graphviz_dot(self, ticket_id):
        """Export the PROV-O RDF Knowledge Graph subgraph for a ticket as Graphviz DOT."""
        ticket = self.tickets.get(ticket_id) or self.emails.get(ticket_id)
        if not ticket:
            raise KeyError("Unknown ticket_id")
        return self.knowledge_graph.to_graphviz_dot(
            shipment_id=ticket.get("shipment_id"),
            account_id=ticket.get("account_id"),
        )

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
                "erp_audit_triple_count": len(ERP_AUDIT_SHAPES),
                "shapes": ["ActionShape", "CreditPreviewShape"],
                "erp_audit_shapes": [
                    "S1-ControlledNeedsOwnLicence",
                    "S7-TelemetryGapNeedsQAHold",
                    "D1-ExportsAgree",
                ],
            },
            "safe_tools": {
                "registered": self.safe_tools.registered_tools(),
                "forbidden": self.safe_tools.forbidden_tools(),
            },
            "versions": self.versions,
        }

    def _decode_email_body(self, msg):
        return decode_email_body(msg)

    def _load_emails(self, relative_dir):
        return self.store._load_emails(relative_dir)

    def process_email(self, email_id):
        record = self.emails.get(email_id)
        if not record:
            raise KeyError("Unknown email_id")
        return self._process_record(record, persist_trace=False)

    def lookup_shipment(self, shipment_id):
        return self.store.lookup_shipment(shipment_id)

    def lookup_account(self, account_id):
        return self.store.lookup_account(account_id)

    def lookup_inventory_lot(self, lot_id, hub=None):
        return self.store.lookup_inventory_lot(lot_id, hub=hub)

    def _select_active_staff(self, target_queue, hub=None, amount_usd=None):
        return select_active_staff(self.staff, target_queue, hub=hub, amount_usd=amount_usd)

    def _staff_summary(self, staff_id):
        return staff_summary(self.staff, staff_id)

    def _resolve_effective_contract(self, account):
        return self.store.resolve_effective_contract(account)

    def _resolve_product_and_hub(self, text, extracted):
        return self.store.resolve_product_and_hub(text, extracted)

    def _is_platinum_account(self, account):
        return self.store.is_platinum_account(account)

    def preview_reshipment(self, shipment, account, replacement_lot, approver):
        return build_reshipment_preview(
            shipment,
            account,
            replacement_lot,
            approver,
            expedite=self._is_platinum_account(account),
        )

    @staticmethod
    def _is_gene_therapy_product(product):
        return is_gene_therapy_product(product)

    def _lot_meets_reshipment_requirements(self, lot, requested_qty=1):
        return lot_meets_reshipment_requirements(lot, requested_qty=requested_qty, reference_date=self.reference_date)

    def _select_active_by_role(self, role, hub=None, amount_usd=None, exclude_staff_id=None):
        return select_active_by_role(
            self.staff,
            role,
            hub=hub,
            amount_usd=amount_usd,
            exclude_staff_id=exclude_staff_id,
        )

    def preview_credit_memo(self, shipment, account, amount_usd, reason_code, approver, secondary_approver=None):
        return build_credit_memo_preview(
            shipment,
            account,
            amount_usd,
            reason_code,
            approver,
            secondary_approver=secondary_approver,
        )

    def preview_escalate_ticket(self, ticket_id, escalation, summary, evidence_refs):
        return build_escalate_ticket_preview(ticket_id, escalation, summary, evidence_refs)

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

        scope_eval = evaluate_scope_rule(text, understanding, shipment)
        scope_blocked = scope_eval["scope_blocked"]
        explicit_in_scope_info = scope_eval["explicit_in_scope_info"]
        if scope_blocked:
            disposition = scope_eval["disposition"]
            summary = scope_eval["summary"]
            escalation = scope_eval["escalation"]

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
        if excursion and excursion.get("disposition") != "WITHIN_STABILITY":
            validation_actions.add("confirm_clinical_usability")

        hard_blocks = evaluate_ticket_hard_blocks(
            text=text,
            shipment=shipment,
            account=account,
            product=product,
            lot=lot,
            excursion=excursion,
            validation_actions=validation_actions,
            understanding=understanding,
            credit_splitting_requested=credit_splitting_requested,
            credit_splitting_rule=self.credit_splitting_rule,
            lots_map=self.lots,
            staff_map=self.staff,
            effective_contract=self._resolve_effective_contract(account),
            disposition=disposition,
            escalation=escalation,
            reference_date=self.reference_date,
        )
        disposition = hard_blocks["disposition"]
        blocked_actions.extend(hard_blocks["blocked_actions"])
        blocked_actions = list(dict.fromkeys(blocked_actions))
        escalation = hard_blocks["escalation"]
        trace["steps"].extend(hard_blocks["trace_steps"])
        wants_credit = hard_blocks["wants_credit"]

        shacl_understanding = dict(understanding)
        shacl_understanding["credit_splitting_requested"] = credit_splitting_requested
        shacl_understanding["unverified_destination_requested"] = hard_blocks["unverified_destination_requested"]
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
            credit_plan = evaluate_credit_approval_plan(
                shipment,
                hub,
                self.staff,
                select_staff_fn=self._select_active_staff,
                select_by_role_fn=self._select_active_by_role,
            )
            credit_amount = credit_plan["credit_amount"]
            target_queue = credit_plan["target_queue"]
            approver = credit_plan["approver"]
            secondary_approver = credit_plan["secondary_approver"]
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
                    "priority": "HIGH" if credit_amount > CREDIT_OPS_LEAD_MAX_USD else "NORMAL",
                    "reason": (
                        f"Credit memo preview (${credit_amount:,.2f}) ready for dual sign-off (Finance Controller + VP Operations)"
                        if credit_amount > CREDIT_OPS_LEAD_MAX_USD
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
        if is_reshipment_with_subrogation_eligible(
            shipment,
            disposition,
            validation_actions,
            product,
            lot,
            account,
            reference_date=self.reference_date,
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

        recall_mention_non_recalled, secondary_qa = evaluate_non_recalled_recall_mention(
            lot, text, escalation, hub, self.staff
        )
        if secondary_qa:
            escalation["secondary_staff"] = secondary_qa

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
            evaluated_rules = evaluate_business_rules(
                self.store,
                shipment=shipment,
                account=account,
                product=product,
                lot=lot,
                excursion=excursion,
                requested_actions=validation_actions,
                credit_splitting_requested=credit_splitting_requested,
                unverified_destination_requested=shacl_understanding["unverified_destination_requested"],
                spoofed_override_claimed=bool(understanding.get("spoofed_or_verbal_override_claimed")),
                reference_date=self.reference_date,
            )
            trace["rule_results"] = [r.to_dict() for r in evaluated_rules]
            trace["rule_decision"] = decide_from_rule_results(evaluated_rules, requested_actions=validation_actions)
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
        return evaluate_excursion(log, product, account)

    def _summary_for_shipment(self, ticket, shipment, account, product, lot):
        return summary_for_shipment(self.store, ticket, shipment, account, product, lot)

    def _summary_without_shipment(self, ticket, account, extracted=None):
        return summary_without_shipment(self.store, ticket, account, extracted=extracted)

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
        return evaluate_rule_graph(
            self.rule_graph,
            excursion,
            text,
            effective_contract=self._resolve_effective_contract(account),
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
        return build_evidence_refs(ticket, shipment, product, lot)
