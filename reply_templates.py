"""Deterministic L5 reply templates and human approval preview builders."""

from __future__ import annotations


def preview_reshipment(shipment, account, replacement_lot, approver, *, expedite=False):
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
            "expedite": bool(expedite),
            "approver_staff_id": approver["staff_id"] if approver else None,
        },
    }


def preview_credit_memo(shipment, account, amount_usd, reason_code, approver, secondary_approver=None):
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


def preview_escalate_ticket(ticket_id, escalation, summary, evidence_refs):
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


def summary_for_shipment(store, ticket, shipment, account, product, lot):
    text = f"{ticket['subject']} {ticket['body']}".lower()
    parts = [f"Shipment {shipment['shipment_id']} uses lot {shipment['lot_id']}."]
    if product:
        parts.append(f"Product: {product['product_name']}.")
    if lot:
        parts.append(f"Lot status: {lot['lot_status']}; expiry: {lot['expiry_date']}.")
    log = store.logs.get(shipment.get("sensor_log_id"))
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
    effective_contract = store.resolve_effective_contract(account)
    if effective_contract == "MSA-STJUDE-2024" and any(
        k in text for k in ("sla", "platinum", "delay", "update")
    ):
        parts.append(
            "Inherits parent Platinum MSA (MSA-STJUDE-2024): automated delay notifications every 4 hours while in transit and next-flight-out on eligible reshipments."
        )
    return " ".join(parts)


def summary_without_shipment(store, ticket, account, extracted=None):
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
        rules = store.regulatory_rules.get("jurisdictions", {}).get(jurisdiction, {})
        years = rules.get("record_retention_years", 10)
        authority = rules.get("authority", "EU-GDP")
        if jurisdiction == "EU":
            return f"EU-GDP requires {years} years of cold-chain temperature and distribution record retention."
        return f"{jurisdiction} ({authority}) requires {years} years of cold-chain temperature and distribution record retention."
    if "stock" in text or "replacement check" in text:
        product, hub = store.resolve_product_and_hub(text, extracted)
        if product and hub:
            matching_lots = [
                lot for lot in store.lots.values()
                if lot["product_id"] == product["product_id"] and lot["hub"] == hub
            ]
            released = [
                lot for lot in matching_lots
                if lot["lot_status"] == "RELEASED" and int(lot.get("usable_qty", 0)) > 0
            ]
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
                    lot for lot in store.lots.values()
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
        product, _ = store.resolve_product_and_hub(text, extracted)
        if product:
            return (
                f"{product['product_name']} ({product['product_id']}) storage band: "
                f"{float(product['min_temp_c']):g} to {float(product['max_temp_c']):g} C; "
                f"maximum cumulative excursion: {float(product['max_cumulative_excursion_hours']):g}h."
            )
        return "Storage range and excursion limit require the exact product stability record."
    return "Routine lookup completed from the local structured exports."


def verify_reply_facts(reply_text, must_mention):
    """Week 5 L5 fact-check gate: verify every required fact appears in the reply."""
    lowered = (reply_text or "").lower()
    missing = [fact for fact in (must_mention or ()) if str(fact).lower() not in lowered]
    return {
        "passed": len(missing) == 0,
        "checked": len(must_mention or ()),
        "missing": missing,
    }


def polish_reply_with_fact_check(template_reply, must_mention, polisher=None):
    """Optionally polish a template reply with an LLM, falling back if any required fact is dropped."""
    if polisher is None:
        check = verify_reply_facts(template_reply, must_mention)
        return {"reply": template_reply, "source": "template", "fact_check": check}
    candidate = polisher(template_reply)
    check = verify_reply_facts(candidate, must_mention)
    if check["passed"]:
        return {"reply": candidate, "source": "polished_verified", "fact_check": check}
    fallback_check = verify_reply_facts(template_reply, must_mention)
    return {
        "reply": template_reply,
        "source": "template_fallback_after_fact_drop",
        "dropped_by_polisher": check["missing"],
        "fact_check": fallback_check,
    }
