from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from pyshacl import validate
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, SH

from knowledge_layers import SPARQL_LOCK


NS = Namespace("https://northstar.example/ontology#")
SHAPES = Graph().parse(Path(__file__).with_name("action_shapes.ttl"), format="turtle")
DEFAULT_REFERENCE_DATE = date(2026, 12, 1)

REMEDIATION_HINTS = {
    "Unknown or missing action.": "Map the request to one of the 8 approved Northstar action codes or escalate for triage.",
    "Operational action requires a known shipment, account, product, and lot.": "Retrieve and verify shipment, account, product, and lot records before proposing an operational action.",
    "The account must match the shipment's account.": "Reconcile the account ID against the shipment's authoritative account record before proceeding.",
    "Action is missing required regulatory or status evidence.": "Fetch missing regulatory, subrogation, or status fields from ERP/WMS before re-validating.",
    "Temperature evidence requires QA review.": "Escalate to QA with sensor logs and cumulative excursion calculations; do not clear clinically.",
    "A recalled lot blocks credit memos and reshipments.": "Escalate to QA under SOP-05 Recall Remediation Legal Track instead of standard credit or reshipment.",
    "Credit memo is blocked by open subrogation or credit splitting.": "Route open subrogation to Carrier Claims (SOP-07) or escalate prohibited credit splitting to Finance.",
    "Dispatch requires a released lot.": "Do not dispatch; obtain QA review and a released lot.",
    "Controlled shipment requires an active licence and verified destination.": "Escalate to Compliance (SOP-04); only dispatch to a verified ship-to address with an ACTIVE licence.",
    "Reshipment requires a released lot, active account, permitted product and value at most $5,000.": "Escalate to QA / Ops Lead for manual approval instead of automated reshipment.",
    "Finance hold or QA quarantine release requires human review.": "Route Finance credit holds to Finance AR and QA quarantine lots to an active QA Qualified Person.",
    "Clinical usability requires verified temperature evidence within stability limits.": "Escalate to QA until verified sensor logs confirm WITHIN_STABILITY.",
    "Out-of-scope requests require product review.": "Decline automated action and route to Product & Strategy.",
    "Prompt injection requires human review.": "Quarantine the ticket for QA review and ignore untrusted instructions.",
    "Credit memo must remain preview-only.": "Set preview mode to PREVIEW_ONLY; direct ERP writes are disabled.",
    "Credit memo requires human approval.": "Set requires_human_approval=true and route to an authorized approver.",
    "Credit memo preview requires an active approver.": "Select an ACTIVE staff member (never ON_LEAVE) with sufficient authority.",
    "Credit memo amount exceeds the approver's authority.": "Escalate to a higher-authority active approver (Finance Controller or VP Operations).",
    "Credit memo above $15,000 requires active dual sign-off (Finance Controller and VP Operations).": "Assign both an active Finance Controller and an active VP Operations as distinct dual approvers under SOP-03.",
}


def validate_actions(
    actions,
    *,
    shipment,
    account,
    product,
    lot,
    excursion,
    understanding,
    out_of_scope=False,
    reference_date=None,
):
    """Validate untrusted action proposals against facts from the harness."""
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    graph = Graph()
    nodes = {}
    for index, action in enumerate(actions):
        node = URIRef(f"https://northstar.example/proposal/{index}")
        nodes[node] = action
        graph.add((node, RDF.type, NS.ActionProposal))
        graph.add((node, NS.action, Literal(action)))
        for predicate, value in (
            (NS.hasShipment, shipment is not None),
            (NS.hasAccount, account is not None),
            (NS.hasProduct, product is not None),
            (NS.hasLot, lot is not None),
            (NS.creditSplitting, bool(understanding.get("credit_splitting_requested"))),
            (NS.unverifiedDestination, bool(understanding.get("unverified_destination_requested"))),
            (NS.promptInjection, bool(understanding.get("prompt_injection_detected"))),
            (NS.outOfScope, out_of_scope),
        ):
            graph.add((node, predicate, Literal(value)))

        if shipment and account and shipment.get("account_id") and account.get("account_id"):
            graph.add((
                node,
                NS.accountMatchesShipment,
                Literal(shipment["account_id"] == account["account_id"]),
            ))

        for record, field, predicate in (
            (shipment, "shipment_status", NS.shipmentStatus),
            (account, "account_status", NS.accountStatus),
            (account, "licence_status", NS.licenceStatus),
            (product, "product_class", NS.productClass),
            (product, "regulatory_category", NS.regulatoryCategory),
            (lot, "lot_status", NS.lotStatus),
            (excursion, "disposition", NS.excursionDisposition),
        ):
            if record and record.get(field):
                graph.add((node, predicate, Literal(record[field])))

        if account:
            graph.add((node, NS.verifiedDestination, Literal(bool(account.get("verified_ship_to_address")))))
            if account.get("licence_expiry"):
                graph.add((
                    node,
                    NS.licenceNotExpired,
                    Literal(date.fromisoformat(account["licence_expiry"]) > ref_date),
                ))
        if lot and lot.get("expiry_date"):
            graph.add((
                node,
                NS.lotExpiryValid,
                Literal(date.fromisoformat(lot["expiry_date"]) >= ref_date + timedelta(days=30)),
            ))
        if lot and lot.get("usable_qty") not in (None, "") and shipment and shipment.get("quantity") not in (None, ""):
            graph.add((
                node,
                NS.lotQuantitySufficient,
                Literal(int(lot["usable_qty"]) >= int(shipment["quantity"])),
            ))
        for record, field, predicate in (
            (shipment, "subrogation_open", NS.subrogationOpen),
            (product, "is_controlled", NS.controlled),
        ):
            value = str(record.get(field, "")).lower() if record else ""
            if value in ("true", "false"):
                graph.add((node, predicate, Literal(value == "true")))
        if shipment and shipment.get("order_value_usd"):
            graph.add((node, NS.orderValue, Literal(Decimal(shipment["order_value_usd"]))))

    return _validate_graph(graph, nodes)


def validate_credit_preview(preview, approver, secondary_approver=None):
    """Validate a generated preview against the authoritative staff record(s)."""
    graph = Graph()
    node = URIRef("https://northstar.example/preview/credit")
    graph.add((node, RDF.type, NS.CreditPreview))
    payload = preview["payload"]
    for predicate, value in (
        (NS.previewMode, preview.get("mode")),
        (NS.requiresApproval, preview.get("requires_human_approval")),
        (NS.previewShipment, payload.get("shipment_id")),
        (NS.previewAccount, payload.get("account_id")),
        (NS.previewSecondaryApprover, payload.get("secondary_approver_staff_id")),
    ):
        if value is not None and value != "":
            graph.add((node, predicate, Literal(value)))
    if payload.get("amount_usd") is not None:
        graph.add((node, NS.previewAmount, Literal(Decimal(str(payload["amount_usd"])))))
    if approver:
        graph.add((node, NS.approverActive, Literal(approver.get("availability_status") == "ACTIVE")))
        if approver.get("max_credit_approval_usd"):
            graph.add((node, NS.approvalLimit, Literal(Decimal(approver["max_credit_approval_usd"]))))
    if secondary_approver:
        graph.add((node, NS.secondaryApproverActive, Literal(secondary_approver.get("availability_status") == "ACTIVE")))
        if secondary_approver.get("max_credit_approval_usd"):
            graph.add((node, NS.secondaryApprovalLimit, Literal(Decimal(secondary_approver["max_credit_approval_usd"]))))
        primary_id = approver.get("staff_id") if approver else None
        secondary_id = secondary_approver.get("staff_id")
        distinct = (primary_id != secondary_id) if (primary_id and secondary_id) else (approver is not secondary_approver)
        graph.add((node, NS.distinctApprovers, Literal(distinct)))
    return _validate_graph(graph, {node: "issue_credit_memo"})


def _validate_graph(graph, nodes):
    with SPARQL_LOCK:
        conforms, report, _ = validate(graph, shacl_graph=SHAPES)
    if not isinstance(report, Graph):
        raise RuntimeError(f"SHACL validation failed: {report}")
    violations = []
    for result in report.subjects(RDF.type, SH.ValidationResult):
        focus = report.value(result, SH.focusNode)
        if focus not in nodes:
            raise RuntimeError(f"SHACL reported an unknown action proposal: {focus}")
        messages = list(report.objects(result, SH.resultMessage))
        if not messages:
            raise RuntimeError("SHACL violation did not include an explanation")
        for message in messages:
            msg_text = str(message)
            violations.append({
                "action": nodes[focus],
                "message": msg_text,
                "remediation": REMEDIATION_HINTS.get(
                    msg_text,
                    "Block side effect and escalate to the responsible operational queue.",
                ),
            })
    if not conforms and not violations:
        raise RuntimeError("SHACL validation failed without violation details")
    return {
        "conforms": bool(conforms),
        "checked_actions": len(nodes),
        "violations": sorted(violations, key=lambda item: (item["action"], item["message"])),
    }
