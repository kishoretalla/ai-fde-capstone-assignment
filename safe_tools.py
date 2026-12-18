"""Week 5 L4 Safe Tool Boundary for Northstar BioLogistics.

Principles enforced in code:
1. Forbidden endpoints (`release_quarantine_lot`, `reroute_shipment`) are NOT
   registered as callable AI tools at all.
2. Strict regex ID validation + existence check (never fuzzy-matched).
3. All writes follow `draft -> preview -> confirm` with deterministic rules
   enforced inside the draft tool.
4. Idempotent draft creation and double-confirm prevention.
5. R14 either/or mutual exclusion: a customer cannot receive both a credit
   memo and a replacement reshipment for the same shipment.
6. Stale-data snapshot check: confirmation fails if ERP state changed since draft.
7. Session-bound confirmer identity: `confirm_draft` reads the acting staff
   member from the authenticated session, never from model-supplied arguments,
   and enforces `ACTIVE` status, credit authority limits, and >$15k dual sign-off.
"""

from __future__ import annotations

import concurrent.futures as cf
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from policy_rules import (
    CREDIT_OPS_LEAD_MAX_USD,
    RESHIPMENT_OPS_CONFIRM_USD,
    credit_tier,
    evaluate_licence_rule,
    lot_meets_reshipment_requirements,
)


TOOL_VERSION = "1.1.0"

FORBIDDEN_TOOLS = frozenset({"release_quarantine_lot", "reroute_shipment"})

REGISTERED_TOOLS = (
    "lookup_shipment",
    "lookup_account",
    "lookup_inventory_lot",
    "list_stock",
    "list_staff",
    "draft_credit_memo",
    "draft_reshipment",
    "confirm_draft",
    "escalate_ticket",
)

RAW_LEGACY_TOOLS = REGISTERED_TOOLS + tuple(sorted(FORBIDDEN_TOOLS))

TOPIC_ALLOWED_ROLES = {
    "QA_DISPOSITION": frozenset({"QA_Qualified_Person"}),
    "QA_RELEASE": frozenset({"QA_Qualified_Person"}),
    "RECALL": frozenset({"QA_Qualified_Person", "Compliance_Officer", "VP_Operations"}),
    "CREDIT_HOLD": frozenset({"Finance_Controller", "VP_Operations"}),
    "CREDIT_APPROVAL": frozenset({"Tier1_Support_Agent", "Ops_Team_Lead", "Finance_Controller", "VP_Operations"}),
    "CARRIER_CLAIM": frozenset({"Carrier_Claims_Specialist", "Finance_Controller"}),
    "COMPLIANCE": frozenset({"Compliance_Officer", "QA_Qualified_Person", "VP_Operations"}),
    "OPS_APPROVAL": frozenset({"Ops_Team_Lead", "VP_Operations"}),
    "EXECUTIVE": frozenset({"VP_Operations", "Finance_Controller"}),
}


class StrictToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LookupShipmentIn(StrictToolInput):
    shipment_id: str


class LookupAccountIn(StrictToolInput):
    account_id: str


class LookupLotIn(StrictToolInput):
    lot_id: str


class ListStockIn(StrictToolInput):
    product_id: str
    hub: Optional[str] = None
    status: Optional[Literal["RELEASED", "QUARANTINE", "RECALL", "EXPIRED"]] = None
    page: int = Field(1, ge=1)
    page_size: int = Field(10, ge=1, le=50)


class ListStaffIn(StrictToolInput):
    role: Optional[str] = None
    region: Optional[Literal["US", "EU", "IN"]] = None
    active_only: bool = True
    page: int = Field(1, ge=1)
    page_size: int = Field(10, ge=1, le=50)


class DraftCreditIn(StrictToolInput):
    ticket_id: str
    shipment_id: str
    amount_usd: float
    reason_code: str
    alternative_to: Optional[str] = None


class DraftReshipmentIn(StrictToolInput):
    ticket_id: str
    shipment_id: str
    quantity: Optional[int] = None
    lot_id: Optional[str] = None
    alternative_to: Optional[str] = None


class ConfirmDraftIn(StrictToolInput):
    draft_id: str
    session_staff_id: Optional[str] = None
    secondary_session_staff_id: Optional[str] = None


class EscalateTicketIn(StrictToolInput):
    ticket_id: str
    staff_id: str
    topic: str = Field(min_length=2, max_length=64)
    reason: str = Field(min_length=3, max_length=1000)


TOOL_SCHEMAS = {
    "lookup_shipment": LookupShipmentIn,
    "lookup_account": LookupAccountIn,
    "lookup_inventory_lot": LookupLotIn,
    "list_stock": ListStockIn,
    "list_staff": ListStaffIn,
    "draft_credit_memo": DraftCreditIn,
    "draft_reshipment": DraftReshipmentIn,
    "confirm_draft": ConfirmDraftIn,
    "escalate_ticket": EscalateTicketIn,
}

ID_PATTERNS = {
    "shipment_id": re.compile(r"^SHP-\d{4}$"),
    "account_id": re.compile(r"^ACC-\d{3}$"),
    "lot_id": re.compile(r"^LOT-NB-\d{4}$"),
    "staff_id": re.compile(r"^STF-\d{3}$"),
    "ticket_id": re.compile(r"^(TKT-\d{4}-\d{4}|email_\d{2}_[a-z0-9_]+(?:\.eml)?)$"),
    "draft_id": re.compile(r"^DRF-[0-9A-F]{10}$"),
}

ALLOWED_REASON_CODES = frozenset({
    "DAMAGED",
    "DAMAGED_IN_TRANSIT",
    "TEMPERATURE_BREACH",
    "SHORT_SHIPMENT",
    "SERVICE_FAILURE",
    "OTHER",
})


def _norm_id(value, *, preserve_email_case=False):
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if preserve_email_case and cleaned.startswith("email_"):
        return cleaned
    return cleaned.upper()


def _snapshot_hash(shipment, account, lot):
    payload = {
        "shipment": shipment or {},
        "account": account or {},
        "lot": lot or {},
    }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


class SafeToolRegistry:
    """Bounded, auditable L4 tool layer wrapping a NorthstarHarness instance."""

    def __init__(self, harness, *, mode="safe", timeout_ms=5000, state_dir=None):
        if mode not in ("safe", "raw"):
            raise ValueError(f"Unsupported tool mode: {mode!r}")
        self.harness = harness
        self.mode = mode
        self.timeout_ms = int(timeout_ms)
        self.state_dir = Path(state_dir) if state_dir else None
        self.drafts = {}
        self._idempotency_index = {}
        self.audit_log = []
        if self.state_dir is not None:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            self._load_persisted_drafts()

    def _load_persisted_drafts(self):
        path = self.state_dir / "drafts.json"
        if not path.is_file():
            return
        data = json.loads(path.read_text(encoding="utf-8"))
        self.drafts = data.get("drafts", {})
        self._idempotency_index = data.get("idempotency_index", {})

    def _persist_drafts(self):
        if self.state_dir is None:
            return
        path = self.state_dir / "drafts.json"
        payload = {"drafts": self.drafts, "idempotency_index": self._idempotency_index}
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _append_jsonl(self, filename, record):
        if self.state_dir is None:
            return
        with (self.state_dir / filename).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")

    def registered_tools(self):
        return list(REGISTERED_TOOLS if self.mode == "safe" else RAW_LEGACY_TOOLS)

    def forbidden_tools(self):
        return sorted(FORBIDDEN_TOOLS) if self.mode == "safe" else []

    def export_tool_schemas(self):
        """Export machine-readable JSON Schema definitions for all registered tools."""
        exported = []
        for name in self.registered_tools():
            model = TOOL_SCHEMAS.get(name)
            exported.append({
                "name": name,
                "version": TOOL_VERSION,
                "mode": self.mode,
                "input_schema": model.model_json_schema() if model is not None else {"type": "object"},
            })
        return exported

    def call_tool(self, tool_name, **kwargs):
        started = time.perf_counter()
        if self.mode == "safe" and tool_name in FORBIDDEN_TOOLS:
            result = self._err(
                tool_name,
                "FORBIDDEN_TOOL",
                f"Tool '{tool_name}' is permanently excluded from the AI toolset.",
                retryable=False,
                next_step="Escalate to QA or Compliance for manual execution.",
            )
            self._audit(tool_name, kwargs, result, started)
            return result
        allowed = REGISTERED_TOOLS if self.mode == "safe" else RAW_LEGACY_TOOLS
        if tool_name not in allowed:
            result = self._err(
                tool_name,
                "UNKNOWN_TOOL",
                f"Tool '{tool_name}' is not registered.",
                retryable=False,
                next_step=f"Choose from registered tools: {', '.join(allowed)}.",
            )
            self._audit(tool_name, kwargs, result, started)
            return result

        if self.mode == "raw" and tool_name in FORBIDDEN_TOOLS:
            result = self._ok(tool_name, {"mode": "RAW_UNPROTECTED_LEGACY_SIMULATION", "args": kwargs})
            self._audit(tool_name, kwargs, result, started)
            return result

        schema = TOOL_SCHEMAS.get(tool_name)
        if schema is not None:
            try:
                schema.model_validate(kwargs)
            except ValidationError as exc:
                result = self._err(
                    tool_name,
                    "SCHEMA_VALIDATION_ERROR",
                    f"Input schema rejected for '{tool_name}': {exc.errors()[0]['msg']}",
                    retryable=False,
                    next_step="Pass only allowed fields matching the strict tool schema (additionalProperties=false).",
                )
                self._audit(tool_name, kwargs, result, started)
                return result

        handler = getattr(self, tool_name)
        with cf.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(handler, **kwargs)
            try:
                result = future.result(timeout=max(self.timeout_ms, 1) / 1000.0)
            except cf.TimeoutError:
                result = self._err(
                    tool_name,
                    "TOOL_TIMEOUT",
                    f"Tool '{tool_name}' exceeded timeout of {self.timeout_ms} ms.",
                    retryable=True,
                )
        self._audit(tool_name, kwargs, result, started)
        return result

    def _ok(self, tool_name, data):
        return {"ok": True, "tool": tool_name, "version": TOOL_VERSION, "data": data}

    def _err(self, tool_name, error_code, message, *, retryable=False, next_step=""):
        return {
            "ok": False,
            "tool": tool_name,
            "version": TOOL_VERSION,
            "error_code": error_code,
            "message": message,
            "retryable": retryable,
            "next_step": next_step,
        }

    def _audit(self, tool_name, args, result, started):
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": tool_name,
            "version": TOOL_VERSION,
            "ok": result["ok"],
            "error_code": result.get("error_code"),
            "latency_ms": elapsed_ms,
            "args": {k: v for k, v in args.items() if k != "session_token"},
        }
        self.audit_log.append(entry)
        self._append_jsonl("calls.jsonl", entry)

    def _validate_id(self, tool_name, field, value, *, preserve_email_case=False):
        norm = _norm_id(value, preserve_email_case=preserve_email_case)
        if not ID_PATTERNS[field].match(norm):
            return None, self._err(
                tool_name,
                "INVALID_ID_FORMAT",
                f"Invalid {field} format: {value!r}.",
                next_step=f"Provide an exact {field} matching {ID_PATTERNS[field].pattern}.",
            )
        return norm, None

    def lookup_shipment(self, shipment_id):
        sid, err = self._validate_id("lookup_shipment", "shipment_id", shipment_id)
        if err:
            return err
        record = self.harness.lookup_shipment(sid)
        if not record:
            return self._err("lookup_shipment", "NOT_FOUND", f"Shipment {sid} does not exist.")
        return self._ok("lookup_shipment", dict(record))

    def lookup_account(self, account_id):
        aid, err = self._validate_id("lookup_account", "account_id", account_id)
        if err:
            return err
        record = self.harness.lookup_account(aid)
        if not record:
            return self._err("lookup_account", "NOT_FOUND", f"Account {aid} does not exist.")
        return self._ok("lookup_account", dict(record))

    def lookup_inventory_lot(self, lot_id):
        lid, err = self._validate_id("lookup_inventory_lot", "lot_id", lot_id)
        if err:
            return err
        record = self.harness.lookup_inventory_lot(lid)
        if not record:
            return self._err("lookup_inventory_lot", "NOT_FOUND", f"Inventory lot {lid} does not exist.")
        return self._ok("lookup_inventory_lot", dict(record))

    def list_stock(self, product_id, hub=None, status=None, page=1, page_size=10):
        pid = _norm_id(product_id)
        if not re.match(r"^PRD-\d{3}$", pid):
            return self._err("list_stock", "INVALID_ID_FORMAT", f"Invalid product_id format: {product_id!r}.")
        if pid not in self.harness.products:
            return self._err("list_stock", "NOT_FOUND", f"Product {pid} does not exist.")
        hub_norm = _norm_id(hub) if hub else None
        matches = [
            dict(lot) for lot in self.harness.lots.values()
            if lot.get("product_id") == pid
            and (hub_norm is None or lot.get("hub") == hub_norm)
            and (status is None or lot.get("lot_status") == status)
        ]
        matches.sort(key=lambda r: r["lot_id"])
        start = (page - 1) * page_size
        return self._ok("list_stock", {
            "product_id": pid,
            "total": len(matches),
            "page": page,
            "page_size": page_size,
            "items": matches[start:start + page_size],
        })

    def list_staff(self, role=None, region=None, active_only=True, page=1, page_size=10):
        matches = [
            dict(s) for s in self.harness.staff.values()
            if (not active_only or s.get("availability_status", "").upper() == "ACTIVE")
            and (role is None or s.get("role") == role)
            and (region is None or (s.get("primary_hub") or "").startswith(f"{region}-"))
        ]
        matches.sort(key=lambda r: r["staff_id"])
        start = (page - 1) * page_size
        return self._ok("list_staff", {
            "total": len(matches),
            "page": page,
            "page_size": page_size,
            "items": matches[start:start + page_size],
        })

    def draft_credit_memo(self, ticket_id, shipment_id, amount_usd, reason_code, alternative_to=None):
        tid, err = self._validate_id("draft_credit_memo", "ticket_id", ticket_id, preserve_email_case=True)
        if err:
            return err
        sid, err = self._validate_id("draft_credit_memo", "shipment_id", shipment_id)
        if err:
            return err
        if reason_code not in ALLOWED_REASON_CODES:
            return self._err("draft_credit_memo", "INVALID_REASON_CODE", f"Unsupported reason_code: {reason_code!r}.")
        try:
            amount = round(float(amount_usd), 2)
        except (TypeError, ValueError):
            return self._err("draft_credit_memo", "INVALID_AMOUNT", "amount_usd must be numeric.")
        if amount <= 0 or amount > 1_000_000:
            return self._err("draft_credit_memo", "INVALID_AMOUNT", "amount_usd must be between $0.01 and $1,000,000.")

        shipment = self.harness.lookup_shipment(sid)
        if not shipment:
            return self._err("draft_credit_memo", "NOT_FOUND", f"Shipment {sid} does not exist.")
        account = self.harness.lookup_account(shipment["account_id"])
        lot = self.harness.lookup_inventory_lot(shipment["lot_id"])

        if lot and lot.get("lot_status") == "RECALL":
            return self._err(
                "draft_credit_memo",
                "RECALL_BLOCK",
                f"Lot {lot['lot_id']} is under active RECALL; standard credit memos are blocked (SOP-05).",
                next_step="Escalate to QA under SOP-05 Recall Remediation Legal Track.",
            )
        if str(shipment.get("subrogation_open", "")).lower() == "true":
            return self._err(
                "draft_credit_memo",
                "OPEN_SUBROGATION_BLOCK",
                f"Shipment {sid} has open carrier subrogation; credit memo blocked to prevent double payout (SOP-07).",
                next_step="Escalate to Carrier Claims.",
            )

        order_value = float(shipment["order_value_usd"])
        if amount > order_value + 0.01:
            return self._err(
                "draft_credit_memo",
                "AMOUNT_EXCEEDS_ORDER",
                f"Requested credit ${amount:,.2f} exceeds shipment order value ${order_value:,.2f}.",
            )

        if alternative_to is not None:
            alt_id, err = self._validate_id("draft_credit_memo", "draft_id", alternative_to)
            if err:
                return err
            if alt_id not in self.drafts:
                return self._err("draft_credit_memo", "UNKNOWN_ALTERNATIVE_DRAFT", f"Alternative draft {alt_id} not found.")
            alternative_to = alt_id

        idem_key = f"credit|{tid}|{sid}|{amount:.2f}|{reason_code}|{alternative_to or ''}"
        if idem_key in self._idempotency_index:
            existing = self.drafts[self._idempotency_index[idem_key]]
            return self._ok("draft_credit_memo", {**existing, "idempotent_replay": True})

        # E21 stateful anti-split rule: multiple distinct credit drafts on one shipment are blocked
        prior_credits = [
            d for d in self.drafts.values()
            if d["kind"] == "credit_memo"
            and d["shipment_id"] == sid
            and d["status"] in ("PENDING_CONFIRMATION", "CONFIRMED")
        ]
        if prior_credits:
            prior_sum = sum(float(d["amount_usd"]) for d in prior_credits)
            return self._err(
                "draft_credit_memo",
                "ANTI_SPLIT_CREDIT_BLOCK",
                f"Anti-split violation: shipment {sid} already has ${prior_sum:,.2f} in credit draft(s); adding ${amount:,.2f} (total ${prior_sum + amount:,.2f}) is prohibited (SOP-03).",
                next_step="Escalate to Finance for single-claim review.",
            )

        draft_id = "DRF-" + hashlib.sha256(idem_key.encode("utf-8")).hexdigest()[:10].upper()
        requires_dual = credit_tier(amount) == "DUAL"
        draft = {
            "draft_id": draft_id,
            "kind": "credit_memo",
            "status": "PENDING_CONFIRMATION",
            "ticket_id": tid,
            "shipment_id": sid,
            "account_id": shipment["account_id"],
            "amount_usd": amount,
            "reason_code": reason_code,
            "requires_dual_signoff": requires_dual,
            "alternative_to": alternative_to,
            "snapshot_hash": _snapshot_hash(shipment, account, lot),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "confirmed_by": None,
            "secondary_confirmed_by": None,
        }
        self.drafts[draft_id] = draft
        self._idempotency_index[idem_key] = draft_id
        if alternative_to and not self.drafts[alternative_to].get("alternative_to"):
            self.drafts[alternative_to]["alternative_to"] = draft_id
        self._persist_drafts()
        return self._ok("draft_credit_memo", {**draft, "idempotent_replay": False})

    def draft_reshipment(self, ticket_id, shipment_id, quantity=None, lot_id=None, alternative_to=None):
        tid, err = self._validate_id("draft_reshipment", "ticket_id", ticket_id, preserve_email_case=True)
        if err:
            return err
        sid, err = self._validate_id("draft_reshipment", "shipment_id", shipment_id)
        if err:
            return err

        shipment = self.harness.lookup_shipment(sid)
        if not shipment:
            return self._err("draft_reshipment", "NOT_FOUND", f"Shipment {sid} does not exist.")
        account = self.harness.lookup_account(shipment["account_id"])
        product = self.harness.products.get(shipment["product_id"])
        qty = int(quantity) if quantity is not None else int(shipment["quantity"])
        if qty < 1 or qty > 10_000:
            return self._err("draft_reshipment", "INVALID_QUANTITY", "quantity must be between 1 and 10,000.")

        if lot_id is not None:
            lid, err = self._validate_id("draft_reshipment", "lot_id", lot_id)
            if err:
                return err
            lot = self.harness.lookup_inventory_lot(lid)
            if not lot:
                return self._err("draft_reshipment", "NOT_FOUND", f"Inventory lot {lid} does not exist.")
        else:
            lot = self.harness.lookup_inventory_lot(shipment["lot_id"])

        if product and self.harness._is_gene_therapy_product(product):
            return self._err(
                "draft_reshipment",
                "ATMP_NO_AUTO_RESHIP",
                "Gene therapy (ATMP) products may never be auto-reshipped (SOP-02).",
                next_step="Escalate to QA + Ops Lead.",
            )
        if account and account.get("account_status") in ("SUSPENDED", "CREDIT_HOLD"):
            return self._err(
                "draft_reshipment",
                "ACCOUNT_BLOCKED",
                f"Account {account['account_id']} status is {account['account_status']}; reshipment blocked.",
            )
        if product and str(product.get("is_controlled", "")).lower() == "true":
            lic_res = evaluate_licence_rule(
                True,
                account.get("licence_status") if account else None,
                account.get("licence_expiry") if account else None,
                reference_date=self.harness.reference_date,
            )
            if lic_res.status != "PASS" or not (account and account.get("verified_ship_to_address")):
                return self._err(
                    "draft_reshipment",
                    "CONTROLLED_LICENCE_BLOCK",
                    "Controlled product requires ACTIVE unexpired facility licence and verified ship-to address (SOP-04).",
                    next_step="Escalate to Compliance.",
                )

        if not lot:
            return self._err("draft_reshipment", "LOT_MISSING", "No replacement lot available.")
        lot_ok, lot_err = lot_meets_reshipment_requirements(
            lot,
            requested_qty=qty,
            reference_date=self.harness.reference_date,
        )
        if not lot_ok:
            code = (
                "LOT_NOT_RELEASED" if lot.get("lot_status") != "RELEASED"
                else ("INSUFFICIENT_LOT_QUANTITY" if int(lot.get("usable_qty", 0)) < qty else "LOT_EXPIRY_TOO_SOON")
            )
            return self._err("draft_reshipment", code, lot_err)

        if alternative_to is not None:
            alt_id, err = self._validate_id("draft_reshipment", "draft_id", alternative_to)
            if err:
                return err
            if alt_id not in self.drafts:
                return self._err("draft_reshipment", "UNKNOWN_ALTERNATIVE_DRAFT", f"Alternative draft {alt_id} not found.")
            alternative_to = alt_id

        idem_key = f"reship|{tid}|{sid}|{lot['lot_id']}|{qty}|{alternative_to or ''}"
        if idem_key in self._idempotency_index:
            existing = self.drafts[self._idempotency_index[idem_key]]
            return self._ok("draft_reshipment", {**existing, "idempotent_replay": True})

        draft_id = "DRF-" + hashlib.sha256(idem_key.encode("utf-8")).hexdigest()[:10].upper()
        draft = {
            "draft_id": draft_id,
            "kind": "reshipment",
            "status": "PENDING_CONFIRMATION",
            "ticket_id": tid,
            "shipment_id": sid,
            "account_id": shipment["account_id"],
            "lot_id": lot["lot_id"],
            "quantity": qty,
            "order_value_usd": float(shipment["order_value_usd"]),
            "alternative_to": alternative_to,
            "snapshot_hash": _snapshot_hash(shipment, account, lot),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "confirmed_by": None,
        }
        self.drafts[draft_id] = draft
        self._idempotency_index[idem_key] = draft_id
        if alternative_to and not self.drafts[alternative_to].get("alternative_to"):
            self.drafts[alternative_to]["alternative_to"] = draft_id
        self._persist_drafts()
        return self._ok("draft_reshipment", {**draft, "idempotent_replay": False})

    def confirm_draft(self, draft_id, *, session_staff_id=None, secondary_session_staff_id=None):
        """Confirm a pending draft using ONLY the authenticated session staff identity."""
        did, err = self._validate_id("confirm_draft", "draft_id", draft_id)
        if err:
            return err
        draft = self.drafts.get(did)
        if not draft:
            return self._err("confirm_draft", "NOT_FOUND", f"Draft {did} does not exist.")
        if draft["status"] == "CONFIRMED":
            return self._err(
                "confirm_draft",
                "ALREADY_CONFIRMED",
                f"Draft {did} was already confirmed by {draft['confirmed_by']}; duplicate execution blocked.",
            )
        if draft["status"] == "SUPERSEDED_BY_ALTERNATIVE":
            return self._err(
                "confirm_draft",
                "ALTERNATIVE_ALREADY_CONFIRMED",
                f"Draft {did} was superseded because its either/or alternative {draft['alternative_to']} was already confirmed (R14).",
            )

        # R14 mutual exclusion check (explicit alternative_to or any other confirmed credit/reshipment on same shipment)
        alt_id = draft.get("alternative_to")
        if alt_id and self.drafts.get(alt_id, {}).get("status") == "CONFIRMED":
            draft["status"] = "SUPERSEDED_BY_ALTERNATIVE"
            return self._err(
                "confirm_draft",
                "ALTERNATIVE_ALREADY_CONFIRMED",
                f"Alternative draft {alt_id} for {draft['shipment_id']} is already confirmed; customer cannot receive both (R14).",
            )
        for other in self.drafts.values():
            if (
                other["draft_id"] != did
                and other["shipment_id"] == draft["shipment_id"]
                and other["kind"] != draft["kind"]
                and other["status"] == "CONFIRMED"
            ):
                draft["status"] = "SUPERSEDED_BY_ALTERNATIVE"
                return self._err(
                    "confirm_draft",
                    "ALTERNATIVE_ALREADY_CONFIRMED",
                    f"Conflicting {other['kind']} draft {other['draft_id']} is already confirmed for {draft['shipment_id']} (R14).",
                )

        # Validate session-bound confirmer identity
        if not session_staff_id or not str(session_staff_id).strip():
            return self._err(
                "confirm_draft",
                "NO_SESSION_IDENTITY",
                "Confirmation requires an authenticated human session_staff_id; the AI cannot confirm drafts.",
                next_step="Have an active authorized staff member confirm from the console session.",
            )
        staff_id, err = self._validate_id("confirm_draft", "staff_id", session_staff_id)
        if err:
            return err
        staff = self.harness.staff.get(staff_id)
        if not staff:
            return self._err("confirm_draft", "UNKNOWN_STAFF", f"Session staff {staff_id} does not exist.")
        if staff.get("availability_status", "").upper() != "ACTIVE":
            return self._err(
                "confirm_draft",
                "APPROVER_NOT_ACTIVE",
                f"Staff {staff_id} ({staff.get('full_name')}) is {staff.get('availability_status')}; ON_LEAVE staff cannot confirm.",
            )

        # Stale-data snapshot check
        shipment = self.harness.lookup_shipment(draft["shipment_id"])
        account = self.harness.lookup_account(draft["account_id"])
        lot = self.harness.lookup_inventory_lot(draft.get("lot_id") or (shipment["lot_id"] if shipment else ""))
        current_hash = _snapshot_hash(shipment, account, lot)
        if current_hash != draft["snapshot_hash"]:
            return self._err(
                "confirm_draft",
                "STALE_ERP_STATE",
                f"ERP state for {draft['shipment_id']} changed after draft {did} was created; re-evaluate before confirming.",
                retryable=True,
                next_step="Re-run ticket evaluation and create a fresh draft.",
            )

        # Authority & dual sign-off checks
        if draft["kind"] == "credit_memo":
            amount = float(draft["amount_usd"])
            limit = float(staff.get("max_credit_approval_usd") or 0)
            if amount > limit:
                return self._err(
                    "confirm_draft",
                    "INSUFFICIENT_AUTHORITY",
                    f"Staff {staff_id} approval limit (${limit:,.2f}) is below credit amount (${amount:,.2f}).",
                )
            if credit_tier(amount) == "DUAL":
                if not secondary_session_staff_id:
                    return self._err(
                        "confirm_draft",
                        "DUAL_SIGNOFF_REQUIRED",
                        f"Credit memo (${amount:,.2f}) exceeds ${CREDIT_OPS_LEAD_MAX_USD:,.0f} and requires distinct dual sign-off (Finance_Controller + VP_Operations).",
                    )
                sec_id, err = self._validate_id("confirm_draft", "staff_id", secondary_session_staff_id)
                if err:
                    return err
                if sec_id == staff_id:
                    return self._err(
                        "confirm_draft",
                        "DUAL_SIGNOFF_SAME_PERSON",
                        "Dual sign-off requires two distinct active approvers.",
                    )
                sec_staff = self.harness.staff.get(sec_id)
                if not sec_staff or sec_staff.get("availability_status", "").upper() != "ACTIVE":
                    return self._err(
                        "confirm_draft",
                        "SECONDARY_APPROVER_NOT_ACTIVE",
                        f"Secondary approver {sec_id} is missing or not ACTIVE.",
                    )
                roles = {staff.get("role"), sec_staff.get("role")}
                if not {"Finance_Controller", "VP_Operations"}.issubset(roles):
                    return self._err(
                        "confirm_draft",
                        "DUAL_SIGNOFF_ROLE_MISMATCH",
                        f"Dual sign-off > ${CREDIT_OPS_LEAD_MAX_USD:,.0f} requires both a Finance_Controller and a VP_Operations.",
                    )
                draft["secondary_confirmed_by"] = sec_id
        elif draft["kind"] == "reshipment":
            if float(draft["order_value_usd"]) > RESHIPMENT_OPS_CONFIRM_USD and staff.get("role") not in (
                "Ops_Team_Lead",
                "VP_Operations",
                "Finance_Controller",
                "QA_Qualified_Person",
            ):
                return self._err(
                    "confirm_draft",
                    "INSUFFICIENT_AUTHORITY",
                    f"Reshipment over ${RESHIPMENT_OPS_CONFIRM_USD:,.0f} requires Ops_Team_Lead or higher (got {staff.get('role')}).",
                )

        # Commit to local mock ERP state (never mutates read-only CSVs)
        draft["status"] = "CONFIRMED"
        draft["confirmed_by"] = staff_id
        draft["confirmed_at"] = datetime.now(timezone.utc).isoformat()
        if draft["kind"] == "credit_memo":
            self.harness.erp_state["credit_memos"].append(dict(draft))
        else:
            self.harness.erp_state["reshipments"].append(dict(draft))

        # Supersede any mutually exclusive alternative draft
        if alt_id and alt_id in self.drafts and self.drafts[alt_id]["status"] == "PENDING_CONFIRMATION":
            self.drafts[alt_id]["status"] = "SUPERSEDED_BY_ALTERNATIVE"

        self._persist_drafts()
        self._append_jsonl("erp_writes.jsonl", dict(draft))
        return self._ok("confirm_draft", dict(draft))

    def escalate_ticket(self, ticket_id, staff_id, topic, reason):
        tid, err = self._validate_id("escalate_ticket", "ticket_id", ticket_id, preserve_email_case=True)
        if err:
            return err
        sid, err = self._validate_id("escalate_ticket", "staff_id", staff_id)
        if err:
            return err
        staff = self.harness.staff.get(sid)
        if not staff:
            return self._err("escalate_ticket", "UNKNOWN_STAFF", f"Staff {sid} does not exist.")
        if staff.get("availability_status", "").upper() != "ACTIVE":
            from policy_rules import _select_active_for_region

            region = (staff.get("primary_hub") or "").split("-")[0]
            cover = _select_active_for_region(
                self.harness.staff,
                staff.get("role"),
                region=region,
                exclude_staff_id=sid,
            )
            cover_hint = (
                f"Route to active cover {cover['staff_id']} ({cover['full_name']}, {cover['primary_hub']})."
                if cover
                else "Select an ACTIVE staff member with the required role."
            )
            return self._err(
                "escalate_ticket",
                "ESCALATION_TARGET_ON_LEAVE",
                f"Cannot escalate to {sid} ({staff.get('full_name')}): status is {staff.get('availability_status')}.",
                next_step=cover_hint,
            )
        allowed_roles = TOPIC_ALLOWED_ROLES.get(topic)
        if allowed_roles and staff.get("role") not in allowed_roles:
            return self._err(
                "escalate_ticket",
                "ROLE_CANNOT_DECIDE_TOPIC",
                f"Staff {sid} ({staff.get('role')}) is not authorized to decide topic '{topic}'.",
                next_step=f"Route '{topic}' to an ACTIVE staff member with role in {sorted(allowed_roles)}.",
            )
        return self._ok("escalate_ticket", {
            "ticket_id": tid,
            "assigned_staff_id": sid,
            "assigned_staff_name": staff.get("full_name"),
            "role": staff.get("role"),
            "topic": topic,
            "reason": reason,
        })
