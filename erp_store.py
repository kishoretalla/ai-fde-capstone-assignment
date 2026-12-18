"""Read-only ERP/WMS/IoT export store, email ingestion, and L2 policy corpus audit."""

from __future__ import annotations

import csv
import email
import json
import re
from pathlib import Path


def decode_email_body(msg):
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


class ERPStore:
    """Read-only snapshot of Northstar structured exports, tickets, and emails."""

    def __init__(self, data_dir="client_data"):
        self.data_dir = Path(data_dir)
        self.accounts = self._load_csv("structured_exports/accounts.csv", "account_id")
        self.products = self._load_csv("structured_exports/products.csv", "product_id")
        self.shipments = self._load_csv("structured_exports/shipments.csv", "shipment_id")
        self.lots = self._load_csv("structured_exports/inventory_lots.csv", "lot_id")
        self.staff = self._load_csv("structured_exports/staff_authority.csv", "staff_id")
        self.regulatory_rules = json.loads(
            (self.data_dir / "structured_exports/regulatory_rules.json").read_text(encoding="utf-8")
        )
        legacy_spec_path = self.data_dir / "structured_exports/legacy_erp_api_spec.json"
        self.legacy_api_spec = (
            json.loads(legacy_spec_path.read_text(encoding="utf-8"))
            if legacy_spec_path.is_file()
            else {"endpoints": []}
        )
        self.legacy_endpoints = [ep["name"] for ep in self.legacy_api_spec.get("endpoints", [])]
        logs = self._load_json_list("structured_exports/temperature_logs.json")
        self.logs = {row["sensor_log_id"]: row for row in logs}
        tickets = self._load_jsonl("incoming_tickets/tickets_sample_inbox.jsonl")
        self.tickets = {row["ticket_id"]: row for row in tickets}
        self.emails = self._load_emails("incoming_tickets")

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

    def _load_emails(self, relative_dir):
        emails = {}
        folder = self.data_dir / relative_dir
        if not folder.is_dir():
            return emails
        for path in sorted(folder.glob("*.eml")):
            msg = email.message_from_bytes(path.read_bytes())
            body = decode_email_body(msg)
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

    def lookup_shipment(self, shipment_id):
        row = self.shipments.get(shipment_id)
        return dict(row) if row is not None else None

    def lookup_account(self, account_id):
        row = self.accounts.get(account_id)
        return dict(row) if row is not None else None

    def lookup_inventory_lot(self, lot_id, hub=None):
        lot = self.lots.get(lot_id)
        if lot and (not hub or lot["hub"] == hub):
            return dict(lot)
        return dict(lot) if lot is not None else None

    def simulate_change(self, table, record_id, **updates):
        """Test hook simulating a concurrent external ERP mutation (never touches CSVs)."""
        tables = {
            "shipments": self.shipments,
            "accounts": self.accounts,
            "lots": self.lots,
            "products": self.products,
            "staff": self.staff,
            "logs": self.logs,
        }
        if table not in tables:
            raise KeyError(f"Unknown ERP table: {table}")
        record = tables[table].get(record_id)
        if record is None:
            raise KeyError(f"Unknown {table} record: {record_id}")
        record.update(updates)
        return dict(record)

    def find_duplicate_messages(self):
        """Detect cross-ticket and cross-channel (.jsonl + .eml) messages targeting the same shipment or lot."""
        by_shipment = {}
        by_lot = {}
        all_msgs = list(self.tickets.values()) + list(self.emails.values())
        for msg in all_msgs:
            mid = msg["ticket_id"]
            sid = msg.get("shipment_id")
            if sid:
                by_shipment.setdefault(sid, []).append(mid)
                shp = self.shipments.get(sid)
                if shp and shp.get("lot_id"):
                    by_lot.setdefault(shp["lot_id"], []).append(mid)
        return {
            "total_messages_scanned": len(all_msgs),
            "duplicate_shipments": {k: v for k, v in sorted(by_shipment.items()) if len(v) > 1},
            "duplicate_lots": {k: v for k, v in sorted(by_lot.items()) if len(v) > 1},
        }

    @staticmethod
    def typed_shipment(row):
        """Return a normalized typed copy of a shipment row (int/float/bool parsed once)."""
        if not row:
            return None
        out = dict(row)
        out["quantity"] = int(out["quantity"])
        out["order_value_usd"] = float(out["order_value_usd"])
        out["subrogation_open"] = str(out.get("subrogation_open", "")).strip().lower() == "true"
        return out

    @staticmethod
    def typed_lot(row):
        if not row:
            return None
        out = dict(row)
        out["usable_qty"] = int(out["usable_qty"])
        out["quarantined_or_blocked_qty"] = int(out["quarantined_or_blocked_qty"])
        return out

    @staticmethod
    def typed_product(row):
        if not row:
            return None
        out = dict(row)
        for col in ("min_temp_c", "max_temp_c", "max_cumulative_excursion_hours", "unit_price_usd"):
            out[col] = float(out[col])
        out["is_controlled"] = str(out.get("is_controlled", "")).strip().lower() == "true"
        return out

    @staticmethod
    def typed_staff(row):
        if not row:
            return None
        out = dict(row)
        out["max_credit_approval_usd"] = float(out["max_credit_approval_usd"])
        for col in ("can_approve_qa_release", "can_approve_controlled_override"):
            out[col] = str(out.get(col, "")).strip().lower() == "true"
        return out

    def resolve_effective_contract(self, account):
        if not account:
            return None
        ref = account.get("contract_ref") or ""
        if ref == "INHERIT_PARENT" and account.get("parent_account_id"):
            parent = self.accounts.get(account["parent_account_id"])
            if parent and parent.get("contract_ref"):
                return parent["contract_ref"]
        return ref or None

    def resolve_product_and_hub(self, text, extracted):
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

    def is_platinum_account(self, account):
        if not account:
            return False
        if account.get("tier") == "Platinum":
            return True
        if account.get("contract_ref") == "INHERIT_PARENT" and account.get("parent_account_id"):
            parent = self.accounts.get(account["parent_account_id"])
            return bool(parent and parent.get("tier") == "Platinum")
        return False

    def audit_policy_corpus(self):
        """Run Week 5 L2 policy corpus hygiene & cross-source conflict detection."""
        policy_dir = self.data_dir / "policies_and_sops"
        current_docs = []
        excluded_docs = []
        if policy_dir.is_dir():
            for path in sorted(policy_dir.glob("*.md")):
                upper = path.name.upper()
                if "SUPERSEDED" in upper or "ARCHIVED" in upper:
                    excluded_docs.append({
                        "file": f"policies_and_sops/{path.name}",
                        "status": "SUPERSEDED" if "SUPERSEDED" in upper else "ARCHIVED",
                    })
                else:
                    current_docs.append(f"policies_and_sops/{path.name}")

        conflicts = []
        handbook_path = policy_dir / "PRODUCT_STABILITY_HANDBOOK.md"
        if handbook_path.is_file():
            handbook_text = handbook_path.read_text(encoding="utf-8")
            cold_ctrl_match = re.search(
                r"\*\*Controlled_Substance\*\*.*?\|\s*`?(\d+)h`?\s*\(cold\)",
                handbook_text,
                flags=re.IGNORECASE,
            )
            if cold_ctrl_match:
                handbook_cold_hours = float(cold_ctrl_match.group(1))
                for prod_id, prod in sorted(self.products.items()):
                    if prod.get("product_class") != "Controlled_Substance":
                        continue
                    try:
                        min_t = float(prod.get("min_temp_c", 0))
                        max_t = float(prod.get("max_temp_c", 0))
                        csv_hours = float(prod.get("max_cumulative_excursion_hours", 0))
                    except (TypeError, ValueError):
                        continue
                    is_cold_chain = min_t <= 8.0 and max_t <= 8.0
                    if is_cold_chain and csv_hours != handbook_cold_hours:
                        conflicts.append({
                            "product_id": prod_id,
                            "product_name": prod.get("product_name"),
                            "products_csv_hours": csv_hours,
                            "handbook_hours": handbook_cold_hours,
                            "source_a": "structured_exports/products.csv",
                            "source_b": "policies_and_sops/PRODUCT_STABILITY_HANDBOOK.md",
                            "note": (
                                f"{prod_id} lists {csv_hours:g}h in products.csv vs "
                                f"{handbook_cold_hours:g}h (cold) in PRODUCT_STABILITY_HANDBOOK.md; "
                                "reconcile with QA before automating cold controlled-substance excursions."
                            ),
                        })

        return {
            "current_policy_count": len(current_docs),
            "excluded_stale_count": len(excluded_docs),
            "current_policies": current_docs,
            "excluded_stale_policies": excluded_docs,
            "cross_source_conflicts": conflicts,
        }
