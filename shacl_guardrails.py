from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from pyshacl import validate
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, SH, XSD

from knowledge_layers import SPARQL_LOCK


NS = Namespace("https://northstar.example/ontology#")
SHAPES = Graph().parse(Path(__file__).with_name("action_shapes.ttl"), format="turtle")
DEFAULT_REFERENCE_DATE = date(2026, 12, 1)

ERP_AUDIT_SHAPES_TTL = """
@prefix ns:  <https://northstar.example/ontology#> .
@prefix sh:  <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ns:AuditPrefixes
    sh:declare [
        sh:prefix "ns" ;
        sh:namespace "https://northstar.example/ontology#"^^xsd:anyURI ;
    ] .

ns:S1-ControlledNeedsOwnLicence
    a sh:NodeShape ;
    sh:targetClass ns:ErpShipment ;
    sh:sparql [
        sh:severity sh:Violation ;
        sh:prefixes ns:AuditPrefixes ;
        sh:message "S1 · {?shipId} ({?shipStatus}) carries controlled product {?prodId} to {?accId}, whose own licence {?licId} is {?licStatus} (expiry {?expiry}). On {?today} it must be ACTIVE and expire after today; a parent's licence never counts (SOP-04 §2.1)." ;
        sh:select \"\"\"
            SELECT $this ?shipId ?shipStatus ?prodId ?accId ?licId ?licStatus ?expiry ?today WHERE {
                $this ns:identifier ?shipId ;
                      ns:shipmentStatus ?shipStatus ;
                      ns:forProduct ?prod ;
                      ns:forAccount ?acc ;
                      ns:asOfDate ?today .
                FILTER (?shipStatus IN ("IN_TRANSIT", "PENDING_DISPATCH", "BLOCKED_COMPLIANCE", "DELAYED_IN_TRANSIT", "HELD_FINANCE", "HELD_QA"))
                ?prod ns:controlled true ; ns:identifier ?prodId .
                ?acc ns:identifier ?accId ;
                     ns:licenceId ?licId ;
                     ns:licenceStatus ?licStatus ;
                     ns:licenceExpiry ?expiry ;
                     ns:licenceValidOnSnapshot ?valid .
                FILTER (?valid = false)
            }
        \"\"\" ;
    ] .

ns:S7-TelemetryGapNeedsQAHold
    a sh:NodeShape ;
    sh:severity sh:Warning ;
    sh:targetClass ns:ErpShipment ;
    sh:sparql [
        sh:severity sh:Warning ;
        sh:prefixes ns:AuditPrefixes ;
        sh:message "S7 · {?sensorId} on {?shipId} reports {?sensorStatus} (a telemetry gap). SOP-01 §2.4 requires a QA quarantine hold, but no QA hold is recorded on {?shipId} ({?shipStatus}) or its lot {?lotId} ({?lotStatus})." ;
        sh:select \"\"\"
            SELECT $this ?shipId ?shipStatus ?sensorId ?sensorStatus ?lotId ?lotStatus WHERE {
                $this ns:identifier ?shipId ;
                      ns:shipmentStatus ?shipStatus ;
                      ns:sensorId ?sensorId ;
                      ns:sensorStatus ?sensorStatus ;
                      ns:hasTelemetryGap true ;
                      ns:forLot ?lot .
                ?lot ns:identifier ?lotId ;
                     ns:lotStatus ?lotStatus .
                FILTER (?shipStatus != "HELD_QA" && ?lotStatus != "QUARANTINE" && ?lotStatus != "RECALL")
            }
        \"\"\" ;
    ] .

ns:D1-ExportsAgree
    a sh:NodeShape ;
    sh:severity sh:Warning ;
    sh:targetClass ns:ErpShipment ;
    sh:sparql [
        sh:severity sh:Warning ;
        sh:prefixes ns:AuditPrefixes ;
        sh:message "D1 · {?shipId} leaves from {?originHub}, but its lot {?lotId} is recorded at {?lotHub}. An inter-hub transfer or a data error: check the WMS." ;
        sh:select \"\"\"
            SELECT $this ?shipId ?originHub ?lotId ?lotHub WHERE {
                $this ns:identifier ?shipId ;
                      ns:originHub ?originHub ;
                      ns:forLot ?lot .
                ?lot ns:identifier ?lotId ;
                     ns:lotHub ?lotHub .
                FILTER (?originHub != ?lotHub)
            }
        \"\"\" ;
    ] .
"""
ERP_AUDIT_SHAPES = Graph().parse(data=ERP_AUDIT_SHAPES_TTL, format="turtle")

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


def audit_erp_exports(accounts, products, shipments, lots, logs, reference_date=None):
    """Run Week 5 L3 SHACL data audit directly over live ERP/WMS/IoT exports.

    Surfaces operational data anomalies (controlled-substance licence violations,
    telemetry gaps missing QA quarantine holds, and shipment/lot hub mismatches)
    that cannot be caught by per-ticket prompting alone.
    """
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    graph = Graph()
    shipment_nodes = {}

    for acc_id, acc in accounts.items():
        node = URIRef(f"https://northstar.example/erp/account/{acc_id}")
        lic_status = (acc.get("licence_status") or "MISSING").strip()
        lic_expiry = (acc.get("licence_expiry") or "").strip()
        lic_id = (acc.get("licence_number") or acc.get("licence_id") or "(none on file)").strip()
        valid_on_snapshot = False
        if lic_status.upper() == "ACTIVE" and lic_expiry:
            try:
                valid_on_snapshot = date.fromisoformat(lic_expiry) > ref_date
            except ValueError:
                valid_on_snapshot = False
        graph.add((node, RDF.type, NS.ErpAccount))
        graph.add((node, NS.identifier, Literal(acc_id)))
        graph.add((node, NS.licenceId, Literal(lic_id)))
        graph.add((node, NS.licenceStatus, Literal(lic_status)))
        graph.add((node, NS.licenceExpiry, Literal(lic_expiry or "-")))
        graph.add((node, NS.licenceValidOnSnapshot, Literal(valid_on_snapshot)))

    for prod_id, prod in products.items():
        node = URIRef(f"https://northstar.example/erp/product/{prod_id}")
        graph.add((node, RDF.type, NS.ErpProduct))
        graph.add((node, NS.identifier, Literal(prod_id)))
        graph.add((node, NS.controlled, Literal(str(prod.get("is_controlled", "")).lower() == "true")))

    for lot_id, lot in lots.items():
        node = URIRef(f"https://northstar.example/erp/lot/{lot_id}")
        graph.add((node, RDF.type, NS.ErpLot))
        graph.add((node, NS.identifier, Literal(lot_id)))
        graph.add((node, NS.lotStatus, Literal(lot.get("lot_status", ""))))
        graph.add((node, NS.lotHub, Literal(lot.get("hub", ""))))

    for shp_id, shp in shipments.items():
        node = URIRef(f"https://northstar.example/erp/shipment/{shp_id}")
        shipment_nodes[node] = shp_id
        graph.add((node, RDF.type, NS.ErpShipment))
        graph.add((node, NS.identifier, Literal(shp_id)))
        graph.add((node, NS.shipmentStatus, Literal(shp.get("shipment_status", ""))))
        graph.add((node, NS.originHub, Literal(shp.get("origin_hub", ""))))
        graph.add((node, NS.asOfDate, Literal(ref_date.isoformat())))
        if shp.get("account_id"):
            graph.add((node, NS.forAccount, URIRef(f"https://northstar.example/erp/account/{shp['account_id']}")))
        if shp.get("product_id"):
            graph.add((node, NS.forProduct, URIRef(f"https://northstar.example/erp/product/{shp['product_id']}")))
        if shp.get("lot_id"):
            graph.add((node, NS.forLot, URIRef(f"https://northstar.example/erp/lot/{shp['lot_id']}")))
        sensor_id = shp.get("sensor_log_id")
        log = logs.get(sensor_id) if sensor_id else None
        if log:
            sensor_status = str(log.get("sensor_status", ""))
            has_gap = "TELEMETRY_GAP" in sensor_status.upper() or "SENSOR_FAULT" in sensor_status.upper()
            graph.add((node, NS.sensorId, Literal(sensor_id)))
            graph.add((node, NS.sensorStatus, Literal(sensor_status)))
            graph.add((node, NS.hasTelemetryGap, Literal(has_gap)))

    with SPARQL_LOCK:
        conforms, report, _ = validate(graph, shacl_graph=ERP_AUDIT_SHAPES)

    violations = []
    warnings = []
    for result in report.subjects(RDF.type, SH.ValidationResult):
        focus = report.value(result, SH.focusNode)
        severity = report.value(result, SH.resultSeverity)
        shape = report.value(result, SH.sourceShape)
        shape_name = str(shape).split("#")[-1] if shape else "UnknownShape"
        entity_id = shipment_nodes.get(focus, str(focus).split("/")[-1])
        for message in report.objects(result, SH.resultMessage):
            item = {
                "shape": shape_name,
                "entity_id": entity_id,
                "severity": "VIOLATION" if severity == SH.Violation else "WARNING",
                "message": str(message),
            }
            if severity == SH.Violation:
                violations.append(item)
            else:
                warnings.append(item)

    violations.sort(key=lambda x: (x["shape"], x["entity_id"]))
    warnings.sort(key=lambda x: (x["shape"], x["entity_id"]))
    return {
        "as_of_date": ref_date.isoformat(),
        "conforms": bool(conforms),
        "shipments_audited": len(shipments),
        "violation_count": len(violations),
        "warning_count": len(warnings),
        "violations": violations,
        "warnings": warnings,
    }


def verify_shacl_threshold_sync():
    """Verify action_shapes.ttl SPARQL FILTER thresholds match centralized policy_rules.py constants."""
    import re
    from policy_rules import CREDIT_OPS_LEAD_MAX_USD, RESHIPMENT_OPS_CONFIRM_USD

    ttl_text = Path(__file__).with_name("action_shapes.ttl").read_text(encoding="utf-8")
    reship_token = str(int(RESHIPMENT_OPS_CONFIRM_USD))
    dual_token = str(int(CREDIT_OPS_LEAD_MAX_USD))
    mismatches = []
    if not re.search(rf"FILTER\s*\(\s*\?value\s*>\s*{re.escape(reship_token)}\s*\)", ttl_text):
        mismatches.append(f"RESHIPMENT_OPS_CONFIRM_USD (FILTER(?value > {reship_token})) missing from action_shapes.ttl")
    if not re.search(rf"FILTER\s*\(\s*\?amount\s*>\s*{re.escape(dual_token)}\s*\)", ttl_text):
        mismatches.append(f"CREDIT_OPS_LEAD_MAX_USD (FILTER(?amount > {dual_token})) missing from action_shapes.ttl")
    return {
        "in_sync": len(mismatches) == 0,
        "reshipment_cap_usd": RESHIPMENT_OPS_CONFIRM_USD,
        "dual_signoff_cap_usd": CREDIT_OPS_LEAD_MAX_USD,
        "mismatches": mismatches,
    }
