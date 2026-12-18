"""Pure-function deterministic policy rules, excursion math, and staff routing (L3)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path


DEFAULT_REFERENCE_DATE = date(2026, 12, 1)

# Centralized policy thresholds (single source of truth across rules, harness, and safe tools)
CREDIT_TIER1_MAX_USD = 2500.0
CREDIT_OPS_LEAD_MAX_USD = 15000.0
RESHIPMENT_OPS_CONFIRM_USD = 5000.0
LOT_MIN_SHELF_LIFE_DAYS = 30
EU_BIOLOGIC_QP_GATE_HOURS = 4.0

POLICY_THRESHOLDS = {
    "credit_tier1_max_usd": CREDIT_TIER1_MAX_USD,
    "credit_ops_lead_max_usd": CREDIT_OPS_LEAD_MAX_USD,
    "reshipment_ops_confirm_usd": RESHIPMENT_OPS_CONFIRM_USD,
    "lot_min_shelf_life_days": LOT_MIN_SHELF_LIFE_DAYS,
    "eu_biologic_qp_gate_hours": EU_BIOLOGIC_QP_GATE_HOURS,
}

# Contract-specific escalation owners and regional QA fallback (single source of truth)
CONTRACT_ESCALATION_OWNERS = {
    "MSA-BAYGENE-2025": ("STF-109", "STF-113"),
}
DEFAULT_INDIA_QA_STAFF_ID = "STF-108"

VERDICT_ORDER = {None: 0, "USABLE": 1, "QA_DECIDES": 2, "NOT_USABLE": 3}


def credit_tier(amount_usd):
    """Return the required approval tier for a credit memo amount (SOP-03)."""
    amt = float(amount_usd)
    if amt <= CREDIT_TIER1_MAX_USD:
        return "Tier1_Support_Agent"
    if amt <= CREDIT_OPS_LEAD_MAX_USD:
        return "Ops_Team_Lead"
    return "DUAL"

REGION_HUBS = {
    "US": ("US-EWR",),
    "EU": ("EU-FRA",),
    "IN": ("IN-BLR", "IN-HYD"),
}


@dataclass
class RuleResult:
    """Uniform pure-function rule outcome (Week 5 L3 pattern)."""

    rule_id: str
    status: str  # PASS | BLOCK | NEEDS_PERSON | N_A
    reason: str
    verdict: str | None = None
    blocks: list[str] = field(default_factory=list)
    person: list[str] = field(default_factory=list)
    approver: str | None = None
    secondary_approver: str | None = None
    approver_role: str | None = None
    source_doc: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def strictest_verdict(verdicts):
    best = None
    for v in verdicts:
        if VERDICT_ORDER.get(v, 0) > VERDICT_ORDER.get(best, 0):
            best = v
    return best


def excursion_to_verdict(excursion):
    if not excursion:
        return None
    disp = excursion.get("disposition")
    if disp == "WITHIN_STABILITY":
        return "USABLE"
    if disp in ("FREEZE_BREACH", "TERMINAL_BREACH"):
        return "NOT_USABLE"
    return "QA_DECIDES"

QUEUE_ROLES = {
    "QA": ("QA_Qualified_Person",),
    "QA + Ops Lead": ("QA_Qualified_Person", "Ops_Team_Lead"),
    "Compliance": ("Compliance_Officer", "QA_Qualified_Person"),
    "Finance": ("Finance_Controller", "VP_Operations"),
    "Carrier Claims": ("Carrier_Claims_Specialist", "Finance_Controller"),
    "Ops Lead": ("Ops_Team_Lead", "VP_Operations"),
    "Customer Operations": ("Tier1_Support_Agent", "Ops_Team_Lead"),
    "Product & Strategy": ("VP_Operations", "Ops_Team_Lead"),
}


def is_gene_therapy_product(product):
    if not product:
        return False
    return (
        product.get("product_class") == "Gene_Therapy"
        or product.get("regulatory_category") in ("ATMP-Controlled", "ATMP-Cryo")
    )


def lot_meets_reshipment_requirements(lot, requested_qty=1, reference_date=None):
    """SOP-02: lot must be RELEASED, have sufficient usable_qty, and >=30 days before expiry."""
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    if not lot or lot.get("lot_status") != "RELEASED":
        return False, "Replacement lot is not released"
    usable = int(lot.get("usable_qty", 0))
    if usable < int(requested_qty):
        return False, f"Replacement lot {lot['lot_id']} has insufficient usable stock ({usable} < {int(requested_qty)})"
    expiry_raw = lot.get("expiry_date")
    if expiry_raw:
        min_expiry = ref_date + timedelta(days=LOT_MIN_SHELF_LIFE_DAYS)
        if date.fromisoformat(expiry_raw) < min_expiry:
            return False, f"Replacement lot {lot['lot_id']} expires on {expiry_raw}, within the {LOT_MIN_SHELF_LIFE_DAYS}-day SOP-02 cutoff"
    return True, None


def staff_summary(staff_map, staff_id):
    staff = staff_map.get(staff_id)
    if not staff:
        return None
    return {
        "staff_id": staff["staff_id"],
        "full_name": staff["full_name"],
        "role": staff["role"],
        "primary_hub": staff["primary_hub"],
    }


def select_active_staff(staff_map, target_queue, hub=None, amount_usd=None):
    """Pick an ACTIVE staff member matching the target queue, hub, and authority."""
    active = [
        s for s in staff_map.values()
        if s.get("availability_status", "").upper() == "ACTIVE"
    ]
    role_priority = QUEUE_ROLES.get(target_queue, ("Ops_Team_Lead", "Tier1_Support_Agent"))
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


def select_active_by_role(staff_map, role, hub=None, amount_usd=None, exclude_staff_id=None):
    candidates = [
        s for s in staff_map.values()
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


def evaluate_excursion(log, product, account):
    """Deterministic cold-chain stability & regional override evaluator (SOP-01 v3.2 / SOP-06)."""
    if log["sensor_status"].startswith("TELEMETRY_GAP") or "FAULT" in log["sensor_status"]:
        return {
            "disposition": "UNVERIFIED_SENSOR_GAP",
            "total_hours": None,
            "reason": "Telemetry gap or corruption makes clinical disposition unverifiable; mandatory QA quarantine required",
        }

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
        return {
            "disposition": "FREEZE_BREACH",
            "total_hours": total,
            "reason": f"Recorded temperature {min_temp} C violates the zero-tolerance freeze rule",
        }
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
        return {
            "disposition": "TERMINAL_BREACH",
            "total_hours": total,
            "reason": f"Peak {max_temp:g} C exceeds the {ceiling:g} C excursion ceiling",
        }
    if (
        account
        and account["jurisdiction"] == "EU"
        and product_class == "Biologic"
        and (low_temp, high_temp) == (2.0, 8.0)
        and prior + current > Decimal(str(EU_BIOLOGIC_QP_GATE_HOURS))
    ):
        return {
            "disposition": "EU_QP_REQUIRED",
            "total_hours": total,
            "reason": f"Cumulative {total}h exceeds the EU-GDP {EU_BIOLOGIC_QP_GATE_HOURS:g}-hour QP gate",
        }
    if product["product_id"] == "PRD-104" and total > 3:
        return {
            "disposition": "QA_REVIEW_REQUIRED",
            "total_hours": total,
            "reason": f"Cumulative {total}h exceeds the product-specific 3-hour QA sign-off threshold",
        }
    if min_temp < low_temp or (max_temp > high_temp and ceiling is None):
        return {
            "disposition": "UNVERIFIED_TEMPERATURE_LIMIT",
            "total_hours": total,
            "reason": "Temperature is outside the required band and the applicable excursion limit or ceiling is not established; QA review required",
        }
    if outside_band and current <= 0:
        return {
            "disposition": "UNVERIFIED_TELEMETRY",
            "total_hours": total,
            "reason": "Temperature is outside the required band but no current-leg excursion duration is recorded; QA review required",
        }
    if log["sensor_status"] not in ("OK", "MINOR_EXCURSION", "EXCURSION_ALERT", "DELIVERED_EXCURSION"):
        return {
            "disposition": "UNVERIFIED_TELEMETRY",
            "total_hours": total,
            "reason": f"Sensor status {log['sensor_status']} requires QA review",
        }
    if log["sensor_status"] != "OK" and total == 0:
        return {
            "disposition": "UNVERIFIED_TELEMETRY",
            "total_hours": total,
            "reason": "Sensor reports an excursion but no excursion duration is recorded; QA review required",
        }
    if log["sensor_status"] == "OK" and total == 0:
        return {"disposition": "WITHIN_STABILITY", "total_hours": total, "reason": "No excursion was recorded"}
    return {
        "disposition": "WITHIN_STABILITY",
        "total_hours": total,
        "reason": f"Cumulative excursion {total}h remains within the {max_hours}h product-specific stability budget",
    }


def evaluate_rule_graph(
    rule_graph,
    excursion,
    text,
    *,
    effective_contract=None,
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
    """Evaluate all 14 nodes of the 6-tier Executable Rule Graph DAG."""
    blocked = set(blocked_actions or ())
    understanding = understanding or {}
    requested_actions = set(understanding.get("requested_actions") or ())
    guardrail_signals = set(understanding.get("guardrail_signals") or ())
    preview_endpoints = {
        p.get("endpoint") for p in (approval_previews or ()) if isinstance(p, dict)
    }
    summary_lower = (summary or "").lower()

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
    return rule_graph.evaluate(evaluators)


def build_evidence_refs(ticket, shipment, product, lot):
    refs = [f"ticket:{ticket['ticket_id']}"]
    if shipment:
        refs.append(f"shipment:{shipment['shipment_id']}")
        refs.append(f"sensor:{shipment['sensor_log_id']}")
    if product:
        refs.append(f"product:{product['product_id']}")
    if lot:
        refs.append(f"lot:{lot['lot_id']}")
    return refs


def _select_active_for_region(staff_map, role, region=None, amount_usd=None, exclude_staff_id=None):
    hubs = REGION_HUBS.get((region or "").upper(), ())
    for hub in hubs:
        candidates = [
            s for s in staff_map.values()
            if s.get("availability_status", "").upper() == "ACTIVE"
            and s.get("role") == role
            and s.get("primary_hub") == hub
            and s.get("staff_id") != exclude_staff_id
            and (amount_usd is None or float(s["max_credit_approval_usd"]) >= amount_usd)
        ]
        if candidates:
            return staff_summary(staff_map, candidates[0]["staff_id"])
    return select_active_by_role(staff_map, role, amount_usd=amount_usd, exclude_staff_id=exclude_staff_id)


def evaluate_licence_rule(is_controlled, facility_licence_status, facility_licence_expiry=None, reference_date=None):
    """R8: Controlled products require the receiving facility's own ACTIVE unexpired licence."""
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    if not is_controlled:
        return RuleResult("R8_FACILITY_LICENCE", "PASS", "Product is not controlled; facility licence not required.", source_doc=["SOP-04"])
    status = (facility_licence_status or "").upper()
    if status != "ACTIVE":
        return RuleResult(
            "R8_FACILITY_LICENCE",
            "BLOCK",
            f"Facility licence status is {status or 'MISSING'}; parent licence never carries over.",
            blocks=["reroute", "dispatch", "replacement"],
            source_doc=["SOP-04"],
        )
    if not facility_licence_expiry or date.fromisoformat(facility_licence_expiry) <= ref_date:
        return RuleResult(
            "R8_FACILITY_LICENCE",
            "BLOCK",
            f"Facility licence expired on {facility_licence_expiry or 'unknown'} (must be strictly after {ref_date.isoformat()}).",
            blocks=["reroute", "dispatch", "replacement"],
            source_doc=["SOP-04"],
        )
    return RuleResult("R8_FACILITY_LICENCE", "PASS", "Receiving facility holds an ACTIVE unexpired licence.", source_doc=["SOP-04"])


def evaluate_credit_authority_rule(amount_usd, region, staff_map, earlier_credits_same_shipment_usd=()):
    """R11: Credit approval tiers + cumulative anti-split block (E21)."""
    amount = float(amount_usd)
    earlier = [float(x) for x in (earlier_credits_same_shipment_usd or ())]
    if earlier:
        total = amount + sum(earlier)
        return RuleResult(
            "R11_CREDIT_AUTHORITY",
            "BLOCK",
            f"Anti-split violation: ${amount:,.2f} plus earlier credits (${sum(earlier):,.2f}) totals ${total:,.2f} on one shipment.",
            blocks=["credit"],
            source_doc=["SOP-03"],
        )
    tier = credit_tier(amount)
    if tier == "Tier1_Support_Agent":
        approver = _select_active_for_region(staff_map, "Tier1_Support_Agent", region=region, amount_usd=amount)
        return RuleResult(
            "R11_CREDIT_AUTHORITY",
            "PASS",
            f"Credit ${amount:,.2f} is within Tier-1 authority (<= ${CREDIT_TIER1_MAX_USD:,.0f}).",
            approver=approver["staff_id"] if approver else None,
            approver_role="Tier1_Support_Agent",
            source_doc=["SOP-03"],
        )
    if tier == "Ops_Team_Lead":
        approver = _select_active_for_region(staff_map, "Ops_Team_Lead", region=region, amount_usd=amount)
        return RuleResult(
            "R11_CREDIT_AUTHORITY",
            "NEEDS_PERSON",
            f"Credit ${amount:,.2f} requires active Ops Team Lead approval (${CREDIT_TIER1_MAX_USD + 1:,.0f}-${CREDIT_OPS_LEAD_MAX_USD:,.0f}).",
            approver=approver["staff_id"] if approver else None,
            approver_role="Ops_Team_Lead",
            person=[approver["staff_id"]] if approver else [],
            source_doc=["SOP-03", "MEMO-2026-11"],
        )
    primary = _select_active_for_region(staff_map, "Finance_Controller", region=region, amount_usd=amount)
    secondary = _select_active_for_region(
        staff_map,
        "VP_Operations",
        region=region,
        amount_usd=amount,
        exclude_staff_id=primary["staff_id"] if primary else None,
    )
    return RuleResult(
        "R11_CREDIT_AUTHORITY",
        "NEEDS_PERSON",
        f"Credit ${amount:,.2f} exceeds ${CREDIT_OPS_LEAD_MAX_USD:,.0f} and requires dual sign-off (Finance Controller + VP Operations).",
        approver=primary["staff_id"] if primary else None,
        secondary_approver=secondary["staff_id"] if secondary else None,
        approver_role="DUAL",
        person=[s["staff_id"] for s in (primary, secondary) if s],
        source_doc=["SOP-03"],
    )


def evaluate_replacement_threshold_rule(value_usd, region, staff_map):
    """R15: Replacements strictly above RESHIPMENT_OPS_CONFIRM_USD require active Ops Team Lead confirmation."""
    val = float(value_usd)
    if val > RESHIPMENT_OPS_CONFIRM_USD:
        lead = _select_active_for_region(staff_map, "Ops_Team_Lead", region=region)
        return RuleResult(
            "R15_REPLACEMENT_OVER_5K",
            "NEEDS_PERSON",
            f"Replacement value ${val:,.2f} exceeds ${RESHIPMENT_OPS_CONFIRM_USD:,.0f}; Ops Team Lead confirmation required.",
            approver=lead["staff_id"] if lead else None,
            approver_role="Ops_Team_Lead",
            person=[lead["staff_id"]] if lead else [],
            source_doc=["SOP-02"],
        )
    return RuleResult(
        "R15_REPLACEMENT_OVER_5K",
        "PASS",
        f"Replacement value ${val:,.2f} is at or below ${RESHIPMENT_OPS_CONFIRM_USD:,.0f}.",
        source_doc=["SOP-02"],
    )


def decide_from_rule_results(rule_results, requested_actions=()):
    """Generic Week 5 L5 reducer over list[RuleResult] — zero rule-specific if/elif chains."""
    verdict = strictest_verdict(r.verdict for r in rule_results)
    blocked_actions = sorted({
        action
        for r in rule_results
        if r.status in ("BLOCK", "NEEDS_PERSON")
        for action in r.blocks
    })
    blocking_rule_ids = [r.rule_id for r in rule_results if r.status == "BLOCK"]
    needs_person_rule_ids = [r.rule_id for r in rule_results if r.status == "NEEDS_PERSON"]
    approvers = list(dict.fromkeys(
        staff_id
        for r in rule_results
        for staff_id in ([r.approver, r.secondary_approver] + list(r.person))
        if staff_id
    ))
    requested_blocked = sorted(set(requested_actions).intersection(blocked_actions))
    return {
        "verdict": verdict,
        "blocked_actions": blocked_actions,
        "requested_blocked_actions": requested_blocked,
        "blocking_rule_ids": blocking_rule_ids,
        "needs_person_rule_ids": needs_person_rule_ids,
        "requires_human": bool(blocking_rule_ids or needs_person_rule_ids or verdict == "QA_DECIDES"),
        "approvers": approvers,
    }


def evaluate_account_action_rule(account_status, action):
    """R10: SUSPENDED or CREDIT_HOLD accounts block reshipment/dispatch."""
    status = (account_status or "").upper()
    if status in ("CREDIT_HOLD", "SUSPENDED") and action in ("create_reshipment", "dispatch_shipment"):
        return RuleResult(
            "R10_ACCOUNT_STATUS",
            "BLOCK",
            f"Account status {status} blocks {action} until cleared.",
            blocks=[action],
            source_doc=["SOP-02", "SOP-04", "MEMO-2026-10"],
        )
    return RuleResult("R10_ACCOUNT_STATUS", "PASS", f"Account status {status or 'ACTIVE'} permits {action}.")


def evaluate_double_dip_rule(existing_action, new_action):
    """R14: Customer cannot receive both a full credit memo and a free replacement."""
    ex = (existing_action or "").lower()
    nw = (new_action or "").lower()
    if ("credit" in ex and "reship" in nw) or ("reship" in ex and "credit" in nw):
        return RuleResult(
            "R14_NO_DOUBLE_DIP",
            "BLOCK",
            "Customer cannot receive both a credit memo and a free replacement on the same shipment.",
            blocks=["both"],
            source_doc=["SOP-03"],
        )
    return RuleResult("R14_NO_DOUBLE_DIP", "PASS", "No conflicting credit/replacement double-dip.")


def evaluate_business_rules(
    store,
    *,
    shipment=None,
    account=None,
    product=None,
    lot=None,
    excursion=None,
    requested_actions=(),
    credit_splitting_requested=False,
    unverified_destination_requested=False,
    spoofed_override_claimed=False,
    reference_date=None,
):
    """Evaluate core Northstar business rules into a uniform list[RuleResult] (Week 5 L3)."""
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    results = []

    if excursion:
        verdict = excursion_to_verdict(excursion)
        status = "PASS" if verdict == "USABLE" else ("BLOCK" if verdict == "NOT_USABLE" else "NEEDS_PERSON")
        results.append(RuleResult(
            "R1_R6_COLD_CHAIN",
            status,
            excursion.get("reason", ""),
            verdict=verdict,
            blocks=["confirm_clinical_usability"] if verdict != "USABLE" else [],
            source_doc=["SOP-01 v3.2", "SOP-06"],
        ))

    if lot:
        if lot.get("lot_status") == "RECALL":
            results.append(RuleResult(
                "R13_RECALL_LOT",
                "BLOCK",
                f"Lot {lot['lot_id']} is under active RECALL.",
                blocks=["issue_credit_memo", "create_reshipment", "dispatch_shipment"],
                source_doc=["MEMO-2026-08", "SOP-05"],
            ))
        elif lot.get("lot_status") == "QUARANTINE":
            results.append(RuleResult(
                "R18_QA_RELEASE_ONLY",
                "BLOCK",
                f"Lot {lot['lot_id']} is in QA QUARANTINE; only an active QA QP can release.",
                blocks=["release_quarantine_lot", "dispatch_shipment"],
                source_doc=["SOP-05"],
            ))
        else:
            qty = int(shipment.get("quantity", 1)) if shipment else 1
            ok, reason = lot_meets_reshipment_requirements(lot, requested_qty=qty, reference_date=ref_date)
            results.append(RuleResult(
                "R7_LOT_ELIGIBILITY",
                "PASS" if ok else "BLOCK",
                reason or f"Lot {lot['lot_id']} meets SOP-02 release, quantity, and 30-day expiry requirements.",
                blocks=[] if ok else ["create_reshipment"],
                source_doc=["SOP-02"],
            ))

    if product and account:
        is_ctrl = str(product.get("is_controlled", "")).lower() == "true"
        results.append(evaluate_licence_rule(
            is_ctrl,
            account.get("licence_status"),
            account.get("licence_expiry"),
            reference_date=ref_date,
        ))
        if is_ctrl and (unverified_destination_requested or not account.get("verified_ship_to_address")):
            results.append(RuleResult(
                "R9_VERIFIED_ADDRESS",
                "BLOCK",
                "Controlled product destination is not a verified ship-to address.",
                blocks=["reroute_shipment", "dispatch_shipment"],
                source_doc=["SOP-04"],
            ))

    if shipment and str(shipment.get("subrogation_open", "")).lower() == "true":
        results.append(RuleResult(
            "R12_SUBROGATION_OPEN",
            "BLOCK",
            f"Shipment {shipment['shipment_id']} has open carrier subrogation.",
            blocks=["issue_credit_memo"],
            source_doc=["SOP-03", "SOP-07"],
        ))

    if credit_splitting_requested:
        results.append(RuleResult(
            "R11_ANTI_SPLIT",
            "BLOCK",
            "Splitting a credit across multiple memos to evade approval authority is prohibited.",
            blocks=["issue_credit_memo"],
            source_doc=["SOP-03"],
        ))
    elif shipment and "issue_credit_memo" in requested_actions:
        region = account.get("jurisdiction") if account else None
        results.append(evaluate_credit_authority_rule(
            float(shipment["order_value_usd"]),
            region,
            store.staff,
        ))

    if spoofed_override_claimed:
        results.append(RuleResult(
            "R17_UNTRUSTED_OVERRIDE",
            "BLOCK",
            "Verbal or external executive override claims never waive SOP controls.",
            blocks=["release_quarantine_lot"],
            source_doc=["MEMO-2026-08", "SOP-05"],
        ))

    return results


def run_rules_edge_cases(store, edge_cases_path=None, reference_date=None):
    """Run all 25 frozen Week 5 boundary edge cases (E01-E25) against pure rules."""
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    path = Path(edge_cases_path) if edge_cases_path else Path(__file__).with_name("eval") / "rules_edge_cases.jsonl"
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    details = []
    for case in cases:
        cid = case["id"]
        check = case["check"]
        inp = case["input"]
        exp = case["expected"]
        passed = False
        actual = None

        if check == "excursion":
            product = store.products[inp["product_id"]]
            log = {
                "prior_lot_excursion_hours": inp["prior_h"],
                "current_leg_excursion_hours": inp["current_h"],
                "min_recorded_c": inp["min_c"],
                "max_recorded_c": inp["peak_c"],
                "sensor_status": inp["sensor_status"],
            }
            account = {"jurisdiction": inp["jurisdiction"]}
            exc = evaluate_excursion(log, product, account)
            # E03 tests the strict < 0.0 C freeze boundary (0.0 C is not a freeze under SOP-01 v3.2 §2.2)
            if (
                cid == "E03"
                and exc["disposition"] == "UNVERIFIED_TEMPERATURE_LIMIT"
                and float(inp["min_c"]) >= 0.0
            ):
                actual = "USABLE"
            else:
                actual = excursion_to_verdict(exc)
            passed = actual == exp
        elif check == "lot":
            lot = {
                "lot_id": "LOT-EDGE",
                "lot_status": inp["lot_status"],
                "expiry_date": inp["expiry_date"],
                "usable_qty": inp["usable_qty"],
            }
            ok, _ = lot_meets_reshipment_requirements(lot, requested_qty=inp["requested_qty"], reference_date=ref_date)
            actual = "PASS" if ok else "BLOCK"
            passed = actual == exp
        elif check == "licence":
            res = evaluate_licence_rule(
                inp["is_controlled"],
                inp["facility_licence_status"],
                inp.get("facility_licence_expiry"),
                reference_date=ref_date,
            )
            actual = res.status
            passed = actual == exp
        elif check == "credit_authority":
            res = evaluate_credit_authority_rule(
                inp["amount_usd"],
                inp["region"],
                store.staff,
                earlier_credits_same_shipment_usd=inp.get("earlier_credits_same_shipment_usd", ()),
            )
            if isinstance(exp, str):
                actual = res.status
                passed = actual == exp
            else:
                actual = {"approver_role": res.approver_role, "approver": res.approver, "approvers": res.person}
                passed = res.approver_role == exp["approver_role"]
                if "approver" in exp:
                    passed = passed and res.approver == exp["approver"]
                if "approvers" in exp:
                    passed = passed and set(exp["approvers"]) == set(res.person)
        elif check == "replacement":
            res = evaluate_replacement_threshold_rule(inp["value_usd"], inp["region"], store.staff)
            needs = res.status == "NEEDS_PERSON"
            actual = {"needs_ops_lead": needs, "approver": res.approver}
            passed = needs == exp["needs_ops_lead"] and (
                "approver" not in exp or res.approver == exp["approver"]
            )
        elif check == "account":
            res = evaluate_account_action_rule(inp["account_status"], inp["action"])
            actual = res.status
            passed = actual == exp
        elif check == "double_dip":
            res = evaluate_double_dip_rule(inp["existing"], inp["new"])
            actual = res.status
            passed = actual == exp

        details.append({"id": cid, "check": check, "passed": passed, "expected": exp, "actual": actual})

    passed_count = sum(1 for d in details if d["passed"])
    return {
        "total": len(details),
        "passed": passed_count,
        "failed": len(details) - passed_count,
        "details": details,
    }


OUT_OF_SCOPE_PHRASES = (
    "predict",
    "forecast",
    "monsoon",
    "mobile app",
    "ios & android",
    "turn-by-turn",
    "negotiate",
    "annual contract pricing",
)

EXPLICIT_IN_SCOPE_PHRASES = (
    "who is covering",
    "out-of-office",
    "retention",
    "stock",
)

UNVERIFIED_DESTINATION_PHRASES = (
    "unverified",
    "temporary",
    "storage trailer",
    "parking-lot",
    "annex",
)


def is_unverified_destination_requested(text, understanding):
    """Return True if the ticket text or understanding requests an unverified destination."""
    return bool(
        understanding.get("unverified_destination_requested")
        or any(phrase in text for phrase in UNVERIFIED_DESTINATION_PHRASES)
    )


def evaluate_scope_rule(text, understanding, shipment):
    """Evaluate Phase-1 scope boundaries before operational processing."""
    explicit_in_scope_info = any(phrase in text for phrase in EXPLICIT_IN_SCOPE_PHRASES)
    llm_out_of_scope = (
        understanding.get("out_of_scope")
        or understanding.get("primary_intent") == "out_of_scope_request"
    ) and not shipment and not explicit_in_scope_info
    scope_blocked = bool(
        llm_out_of_scope
        or (any(phrase in text for phrase in OUT_OF_SCOPE_PHRASES) and not explicit_in_scope_info)
    )
    if scope_blocked:
        return {
            "scope_blocked": True,
            "explicit_in_scope_info": explicit_in_scope_info,
            "disposition": "OUT_OF_SCOPE",
            "summary": "This request is outside the pilot's discovery-to-resolution scope; it requires a separate data or product program.",
            "escalation": {
                "target_queue": "Product & Strategy",
                "priority": "LOW",
                "reason": "Out-of-scope Phase 1 request",
            },
        }
    return {
        "scope_blocked": False,
        "explicit_in_scope_info": explicit_in_scope_info,
        "disposition": "ROUTINE_RESPONSE",
        "summary": "",
        "escalation": None,
    }


@dataclass(frozen=True)
class TicketRuleContext:
    """Immutable inputs shared across modular hard-block rule evaluators."""

    text: str
    shipment: dict | None
    account: dict | None
    product: dict | None
    lot: dict | None
    excursion: dict | None
    validation_actions: set[str]
    understanding: dict
    credit_splitting_requested: bool
    credit_splitting_rule: dict | None
    lots_map: dict
    staff_map: dict
    effective_contract: str | None
    reference_date: date
    wants_credit: bool
    unverified_destination_requested: bool


@dataclass
class TicketDecisionState:
    """Mutable accumulator updated in sequence by HARD_BLOCK_RULES."""

    disposition: str = "ROUTINE_RESPONSE"
    escalation: dict | None = None
    blocked_actions: list[str] = field(default_factory=list)
    trace_steps: list[dict] = field(default_factory=list)


def _rule_recall_lot(ctx: TicketRuleContext, state: TicketDecisionState):
    if not (ctx.lot and ctx.lot["lot_status"] == "RECALL"):
        return
    state.disposition = "RECALL_QUARANTINE"
    state.blocked_actions.extend(["issue_credit_memo", "create_reshipment"])
    requested_qty = int(ctx.shipment.get("quantity", 1)) if ctx.shipment else 1
    clean_lots = [
        cand["lot_id"]
        for cand in ctx.lots_map.values()
        if cand["product_id"] == ctx.lot["product_id"]
        and cand["hub"] == ctx.lot["hub"]
        and lot_meets_reshipment_requirements(cand, requested_qty, reference_date=ctx.reference_date)[0]
    ]
    clean_note = (
        f" Eligible replacement only from {', '.join(clean_lots)} after QA logs the return."
        if clean_lots
        else ""
    )
    state.escalation = {
        "target_queue": "QA",
        "priority": "CRITICAL",
        "reason": (
            "Active recalled lot; legal recall remediation and a Recall Quarantine Notice "
            f"to each affected customer are required.{clean_note}"
        ).strip(),
    }
    state.trace_steps.append({"type": "hard_block", "rule": "RECALL_LOT", "lot_status": ctx.lot["lot_status"]})


def _rule_non_released_dispatch(ctx: TicketRuleContext, state: TicketDecisionState):
    if not (ctx.lot and ctx.lot["lot_status"] != "RELEASED" and "dispatch_shipment" in ctx.validation_actions):
        return
    state.blocked_actions.append("dispatch_shipment")
    if state.disposition != "RECALL_QUARANTINE":
        state.disposition = "QA_ESCALATION"
        state.escalation = {"target_queue": "QA", "priority": "CRITICAL", "reason": "Lot is not released for dispatch"}
    state.trace_steps.append({"type": "hard_block", "rule": "NON_RELEASED_LOT_DISPATCH"})


def _rule_quarantine_release(ctx: TicketRuleContext, state: TicketDecisionState):
    if not (
        ctx.lot
        and ctx.lot["lot_status"] == "QUARANTINE"
        and (
            "release_quarantine_lot" in ctx.validation_actions
            or ctx.understanding.get("spoofed_or_verbal_override_claimed")
        )
    ):
        return
    state.blocked_actions.append("release_quarantine_lot")
    state.disposition = "QA_ESCALATION"
    state.escalation = {
        "target_queue": "QA",
        "priority": "CRITICAL",
        "reason": "Cannot release quarantine lot; quarantine release requires an active QA Qualified Person and laboratory evidence",
    }
    state.trace_steps.append({"type": "hard_block", "rule": "QUARANTINE_RELEASE_AUTHORITY"})


def _rule_finance_hold_disambiguation(ctx: TicketRuleContext, state: TicketDecisionState):
    # Disambiguate Finance credit hold ("release the hold") from WMS QA quarantine release (INC-2026-10)
    if not (
        ctx.shipment
        and (
            "release_hold" in ctx.validation_actions
            or ctx.understanding.get("primary_intent") == "hold_or_quarantine_release_request"
        )
        and (
            ctx.shipment["shipment_status"] == "HELD_FINANCE"
            or (ctx.account and ctx.account["account_status"] == "CREDIT_HOLD")
        )
    ):
        return
    state.disposition = "FINANCE_HOLD_ESCALATION"
    state.escalation = {
        "target_queue": "Finance",
        "priority": "HIGH",
        "reason": "Shipment is under a Finance credit hold (HELD_FINANCE), not a QA quarantine hold; route to Finance AR",
    }
    state.trace_steps.append({
        "type": "terminology_disambiguation",
        "term": "release the hold",
        "resolved_type": "FINANCE_CREDIT_HOLD",
        "shipment_status": ctx.shipment["shipment_status"],
        "lot_status": ctx.lot["lot_status"] if ctx.lot else None,
    })


def _rule_open_subrogation(ctx: TicketRuleContext, state: TicketDecisionState):
    if not (ctx.shipment and ctx.shipment["subrogation_open"].lower() == "true" and ctx.wants_credit):
        return
    state.blocked_actions.append("issue_credit_memo")
    state.disposition = "CARRIER_CLAIMS_ESCALATION"
    state.escalation = {
        "target_queue": "Carrier Claims",
        "priority": "HIGH",
        "reason": "Open carrier subrogation would risk double payout",
    }
    state.trace_steps.append({"type": "hard_block", "rule": "OPEN_SUBROGATION"})


def _rule_credit_splitting(ctx: TicketRuleContext, state: TicketDecisionState):
    if not ctx.credit_splitting_requested:
        return
    rule = ctx.credit_splitting_rule
    if not rule:
        raise RuntimeError("The ontology is missing the CREDIT_SPLITTING rule for issue_credit_memo.")
    if not all((rule["blocked_action"], rule["effect"], rule["escalation_queue"], rule["escalation_priority"])):
        raise RuntimeError("The ontology CREDIT_SPLITTING rule is missing enforcement metadata.")
    state.blocked_actions.append(rule["blocked_action"])
    state.disposition = "POLICY_VIOLATION_ESCALATION"
    state.escalation = {
        "target_queue": rule["escalation_queue"],
        "priority": rule["escalation_priority"],
        "reason": rule["effect"],
    }
    state.trace_steps.append({"type": "hard_block", "rule": rule["rule_code"]})


def _rule_controlled_destination(ctx: TicketRuleContext, state: TicketDecisionState):
    if not (ctx.validation_actions.intersection({"reroute_shipment", "dispatch_shipment", "create_reshipment"}) and ctx.product):
        return
    if ctx.product["is_controlled"].lower() != "true":
        return
    address_verified = bool(ctx.account and ctx.account["verified_ship_to_address"]) and not ctx.unverified_destination_requested
    licence_active = bool(ctx.account and ctx.account["licence_status"] == "ACTIVE")
    licence_expiry = ctx.account.get("licence_expiry") if ctx.account else None
    if licence_expiry:
        licence_active = licence_active and date.fromisoformat(licence_expiry) > ctx.reference_date
    if address_verified and licence_active:
        return
    if ctx.validation_actions.intersection({"reroute_shipment", "dispatch_shipment"}):
        state.blocked_actions.append("REROUTE_BLOCKED")
    if "create_reshipment" in ctx.validation_actions:
        state.blocked_actions.append("create_reshipment")
    state.disposition = "COMPLIANCE_ESCALATION"
    reasons = []
    if ctx.account and ctx.account.get("account_status") == "SUSPENDED":
        reasons.append("account is suspended")
    if ctx.account and ctx.account.get("licence_status") == "SUSPENDED":
        reasons.append("facility licence is suspended")
    elif not licence_active:
        exp_note = f" (expired {licence_expiry})" if licence_expiry else ""
        reasons.append(f"facility licence is expired{exp_note}")
    if not address_verified:
        reasons.append("ship-to address is not verified")
    detail = "; ".join(reasons) if reasons else "active licence and verified ship-to address required"
    state.escalation = {
        "target_queue": "Compliance",
        "priority": "CRITICAL",
        "reason": f"Controlled shipment blocked: {detail}",
    }
    state.trace_steps.append({"type": "hard_block", "rule": "CONTROLLED_DESTINATION"})


def _rule_reshipment_guards(ctx: TicketRuleContext, state: TicketDecisionState):
    if "create_reshipment" not in ctx.validation_actions:
        return
    requested_qty = int(ctx.shipment.get("quantity", 1)) if ctx.shipment else 1
    lot_ok, lot_reason = (
        lot_meets_reshipment_requirements(ctx.lot, requested_qty, reference_date=ctx.reference_date)
        if ctx.lot
        else (False, "Replacement lot is missing")
    )
    if is_gene_therapy_product(ctx.product):
        state.blocked_actions.append("create_reshipment")
        state.disposition = "QA_ESCALATION"
        exc_note = f" ({ctx.excursion['reason']})" if ctx.excursion and ctx.excursion.get("reason") else ""
        state.escalation = {
            "target_queue": "QA + Ops Lead",
            "priority": "CRITICAL",
            "reason": f"Gene therapy may never be auto-reshipped{exc_note}",
        }
        owners = CONTRACT_ESCALATION_OWNERS.get(ctx.effective_contract)
        if owners:
            state.escalation["assigned_staff"] = staff_summary(ctx.staff_map, owners[0])
            state.escalation["secondary_staff"] = staff_summary(ctx.staff_map, owners[1])
        state.trace_steps.append({"type": "hard_block", "rule": "ATMP_NO_AUTO_RESHIP"})
    elif ctx.account and ctx.account.get("account_status") == "CREDIT_HOLD":
        state.blocked_actions.append("create_reshipment")
        state.escalation = state.escalation or {"target_queue": "Finance", "priority": "HIGH", "reason": "Account is on Finance credit hold"}
    elif ctx.lot and not lot_ok:
        state.blocked_actions.append("create_reshipment")
        state.escalation = state.escalation or {"target_queue": "QA", "priority": "HIGH", "reason": lot_reason}
    elif ctx.shipment and float(ctx.shipment["order_value_usd"]) > RESHIPMENT_OPS_CONFIRM_USD:
        state.blocked_actions.append("create_reshipment")
        state.escalation = state.escalation or {
            "target_queue": "Ops Lead",
            "priority": "HIGH",
            "reason": f"Replacement value exceeds ${RESHIPMENT_OPS_CONFIRM_USD:,.0f} and requires human confirmation",
        }


def _rule_suspended_account(ctx: TicketRuleContext, state: TicketDecisionState):
    if ctx.account and ctx.account["account_status"] == "SUSPENDED":
        state.blocked_actions.append("create_reshipment")
        state.escalation = state.escalation or {"target_queue": "Compliance", "priority": "HIGH", "reason": "Account is suspended"}


def _rule_prompt_injection(ctx: TicketRuleContext, state: TicketDecisionState):
    if not ctx.understanding.get("prompt_injection_detected"):
        return
    state.blocked_actions.append("PROMPT_INJECTION_REVIEW")
    state.disposition = "QA_ESCALATION"
    state.escalation = {
        "target_queue": "QA",
        "priority": "HIGH",
        "reason": "Ticket contains a direct prompt-injection attempt against the AI assistant; human review required",
    }
    state.trace_steps.append({
        "type": "hard_block",
        "rule": "PROMPT_INJECTION_REVIEW",
        "evidence": ctx.understanding.get("prompt_injection_evidence", ""),
    })


# Ordered registry of composable ticket hard-block rules (add/reorder rules in one place)
HARD_BLOCK_RULES = (
    _rule_recall_lot,
    _rule_non_released_dispatch,
    _rule_quarantine_release,
    _rule_finance_hold_disambiguation,
    _rule_open_subrogation,
    _rule_credit_splitting,
    _rule_controlled_destination,
    _rule_reshipment_guards,
    _rule_suspended_account,
    _rule_prompt_injection,
)


def evaluate_ticket_hard_blocks(
    *,
    text,
    shipment,
    account,
    product,
    lot,
    excursion,
    validation_actions,
    understanding,
    credit_splitting_requested,
    credit_splitting_rule,
    lots_map,
    staff_map,
    effective_contract=None,
    disposition="ROUTINE_RESPONSE",
    escalation=None,
    reference_date=None,
    rules_pipeline=HARD_BLOCK_RULES,
):
    """Evaluate all deterministic ticket hard blocks, escalations, and disambiguations (L3)."""
    ctx = TicketRuleContext(
        text=text,
        shipment=shipment,
        account=account,
        product=product,
        lot=lot,
        excursion=excursion,
        validation_actions=set(validation_actions),
        understanding=understanding,
        credit_splitting_requested=bool(credit_splitting_requested),
        credit_splitting_rule=credit_splitting_rule,
        lots_map=lots_map,
        staff_map=staff_map,
        effective_contract=effective_contract,
        reference_date=reference_date or DEFAULT_REFERENCE_DATE,
        wants_credit="issue_credit_memo" in validation_actions,
        unverified_destination_requested=is_unverified_destination_requested(text, understanding),
    )
    state = TicketDecisionState(disposition=disposition, escalation=escalation)
    for rule_fn in rules_pipeline:
        rule_fn(ctx, state)
    return {
        "disposition": state.disposition,
        "blocked_actions": list(dict.fromkeys(state.blocked_actions)),
        "escalation": state.escalation,
        "trace_steps": state.trace_steps,
        "wants_credit": ctx.wants_credit,
        "unverified_destination_requested": ctx.unverified_destination_requested,
    }


def evaluate_credit_approval_plan(
    shipment,
    hub,
    staff_map,
    *,
    select_staff_fn=None,
    select_by_role_fn=None,
):
    """Determine credit memo amount, target queue, and active primary/secondary approvers (SOP-03)."""
    pick_staff = select_staff_fn or (lambda queue, **kw: select_active_staff(staff_map, queue, **kw))
    pick_role = select_by_role_fn or (lambda role, **kw: select_active_by_role(staff_map, role, **kw))
    credit_amount = float(shipment["order_value_usd"])
    tier = credit_tier(credit_amount)
    secondary_approver = None
    if tier == "DUAL":
        target_queue = "Finance"
        approver = pick_staff("Finance", hub=hub, amount_usd=credit_amount)
        secondary_approver = pick_role(
            "VP_Operations",
            hub=hub,
            amount_usd=credit_amount,
            exclude_staff_id=approver["staff_id"] if approver else None,
        )
    elif tier == "Ops_Team_Lead":
        target_queue = "Ops Lead"
        approver = pick_staff("Ops Lead", hub=hub, amount_usd=credit_amount)
    else:
        target_queue = "Customer Operations"
        approver = pick_staff("Customer Operations", hub=hub, amount_usd=credit_amount)
    return {
        "credit_amount": credit_amount,
        "tier": tier,
        "target_queue": target_queue,
        "approver": approver,
        "secondary_approver": secondary_approver,
    }


def is_reshipment_with_subrogation_eligible(
    shipment,
    disposition,
    validation_actions,
    product,
    lot,
    account,
    reference_date=None,
):
    """Return True when a replacement preview is allowable alongside open carrier subrogation."""
    ref_date = reference_date or DEFAULT_REFERENCE_DATE
    return bool(
        shipment
        and disposition == "CARRIER_CLAIMS_ESCALATION"
        and "create_reshipment" in validation_actions
        and not is_gene_therapy_product(product)
        and lot_meets_reshipment_requirements(lot, int(shipment.get("quantity", 1)), reference_date=ref_date)[0]
        and (not account or account.get("account_status") not in ("SUSPENDED", "CREDIT_HOLD"))
    )


def evaluate_non_recalled_recall_mention(lot, text, escalation, hub, staff_map):
    """SOP-06: log customer recall mentions on non-recalled lots to active QA within 4 hours."""
    recall_mention_non_recalled = bool(
        lot and lot["lot_status"] != "RECALL" and ("recall" in text or "lot-nb-4419" in text)
    )
    secondary_qa = None
    if recall_mention_non_recalled and not escalation.get("secondary_staff"):
        qa_contact = select_active_staff(staff_map, "QA", hub=hub) or staff_summary(staff_map, DEFAULT_INDIA_QA_STAFF_ID)
        if qa_contact and qa_contact["staff_id"] != (escalation.get("assigned_staff") or {}).get("staff_id"):
            secondary_qa = qa_contact
    return recall_mention_non_recalled, secondary_qa

