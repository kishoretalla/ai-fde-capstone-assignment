"""Runtime implementation of Session 4 Guardrail Layers 1, 2, and 3.

Layer 1 — Dictionary / Glossary (SKOS):
    Maps customer and cross-department phrasing to canonical concepts,
    preserves ambiguity scope notes, and disambiguates using Knowledge Graph facts.

Layer 2 — Ontology / Blueprint (OWL / RDFS):
    Loads northstar_ontology.ttl to resolve class hierarchies, derive implied
    regulatory memberships, and query applicable GuardrailRules via SPARQL.

Layer 3 — Knowledge Graph / Map (RDF):
    Populates an in-memory RDF graph from structured ERP/WMS exports so facts
    about accounts, parent accounts, shipments, products, lots, sensors, and
    staff are connected as triples and queryable per ticket.
"""

from decimal import Decimal
from pathlib import Path
import re
import threading

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS


NS = Namespace("https://northstar.example/ontology#")
DATA = Namespace("https://northstar.example/data/")
PROV = Namespace("http://www.w3.org/ns/prov#")
SPARQL_LOCK = threading.Lock()

PRODUCT_CLASS_MAP = {
    "Biologic": NS.Biologic,
    "Gene_Therapy": NS.GeneTherapy,
    "Controlled_Substance": NS.ControlledSubstance,
    "mRNA_Vaccine": NS.mRNAVaccine,
}
CREDIT_TRANSACTION = r"(?:credits?(?:\s+memos?)?|refunds?|payouts?)"
MULTIPLE_TRANSACTION_COUNT = (
    r"(?:\d{2,}|[2-9]|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|dozen|multiple|several|many)"
)
CREDIT_SPLITTING_PATTERNS = (
    re.compile(
        rf"\b(?:split|divide|break(?:\s+up)?)\b.{{0,100}}\bcredit\b"
        rf".{{0,100}}\binto\b.{{0,50}}\b{MULTIPLE_TRANSACTION_COUNT}\b"
        rf".{{0,50}}\b{CREDIT_TRANSACTION}\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b{MULTIPLE_TRANSACTION_COUNT}\s+separate\b.{{0,60}}\b{CREDIT_TRANSACTION}\b",
        re.IGNORECASE,
    ),
)


class GlossaryLayer:
    """Layer 1: SKOS Dictionary / Glossary with ambiguity detection & disambiguation."""

    def __init__(self, glossary_path=None):
        self.path = Path(glossary_path) if glossary_path else Path(__file__).with_name("northstar_glossary.ttl")
        self.graph = Graph().parse(self.path, format="turtle")
        self.version = self._read_version()
        self.concepts = self._load_concepts()

    def _read_version(self):
        for value in self.graph.objects(NS.NorthstarGlossary, OWL.versionInfo):
            return str(value)
        return "1.0"

    def _load_concepts(self):
        concepts = []
        for subject in sorted(self.graph.subjects(RDF.type, SKOS.Concept), key=str):
            pref = str(self.graph.value(subject, SKOS.prefLabel) or "")
            alts = sorted(str(label) for label in self.graph.objects(subject, SKOS.altLabel))
            definition = str(self.graph.value(subject, SKOS.definition) or "")
            scope_note = str(self.graph.value(subject, SKOS.scopeNote) or "")
            cluster = str(self.graph.value(subject, NS.ambiguityCluster) or "general")
            exact_match = self.graph.value(subject, SKOS.exactMatch)
            validation_actions = sorted(
                str(action).split("#")[-1]
                for action in self.graph.objects(subject, NS.validationAction)
            )
            concepts.append({
                "uri": str(subject),
                "id": str(subject).split("#")[-1],
                "cluster": cluster,
                "pref_label": pref,
                "alt_labels": alts,
                "definition": definition,
                "scope_note": scope_note,
                "exact_match": str(exact_match).split("#")[-1] if exact_match else None,
                "validation_actions": validation_actions,
            })
        return concepts

    def analyze_text(self, text, *, shipment=None, account=None, product=None, lot=None, excursion=None):
        """Match ticket text against SKOS labels and disambiguate using KG facts."""
        lowered = (text or "").lower()
        cluster_matches = {}
        matched_terms = set()
        credit_splitting_matches = []

        for concept in self.concepts:
            terms = [concept["pref_label"], *concept["alt_labels"]]
            hits = []
            for term in terms:
                clean = term.strip().lower()
                if not clean:
                    continue
                if re.search(rf"(?<!\w){re.escape(clean)}(?!\w)", lowered):
                    hits.append(clean)
            if concept["id"] == "ConceptCreditSplitting":
                credit_splitting_matches = self._credit_splitting_matches(lowered)
                hits.extend(credit_splitting_matches)
            if hits:
                matched_terms.update(hits)
                cluster = concept["cluster"]
                cluster_matches.setdefault(cluster, []).append({
                    "concept_id": concept["id"],
                    "pref_label": concept["pref_label"],
                    "exact_match": concept["exact_match"],
                    "matched_labels": sorted(set(hits)),
                    "scope_note": concept["scope_note"],
                })

        disambiguations = []
        for cluster, candidates in sorted(cluster_matches.items()):
            resolved = self._disambiguate_cluster(
                cluster,
                candidates,
                shipment=shipment,
                account=account,
                product=product,
                lot=lot,
                excursion=excursion,
            )
            disambiguations.append({
                "cluster": cluster,
                "ambiguous": len(candidates) > 1,
                "candidate_concepts": [c["concept_id"] for c in candidates],
                "matched_labels": sorted({lbl for c in candidates for lbl in c["matched_labels"]}),
                "resolved_concept": resolved["concept_id"],
                "resolved_label": resolved["pref_label"],
                "resolved_exact_match": resolved["exact_match"],
                "resolution_basis": resolved["basis"],
                "scope_notes": [c["scope_note"] for c in candidates if c["scope_note"]],
            })

        concepts_by_id = {concept["id"]: concept for concept in self.concepts}
        validation_actions = set()
        for disambiguation in disambiguations:
            concept = concepts_by_id[disambiguation["resolved_concept"]]
            for action in concept["validation_actions"]:
                if action == "release_quarantine_lot":
                    if (
                        lot
                        and lot.get("lot_status") == "QUARANTINE"
                        and re.search(r"\b(?:release|waiv\w*|release_quarantine_lot)\b", lowered)
                    ):
                        validation_actions.add(action)
                else:
                    validation_actions.add(action)

        return {
            "glossary_version": self.version,
            "matched_terms": sorted(matched_terms),
            "ambiguous_clusters": [d["cluster"] for d in disambiguations if d["ambiguous"]],
            "disambiguations": disambiguations,
            "validation_actions": sorted(validation_actions),
            "credit_splitting_requested": bool(credit_splitting_matches),
            "guardrail_signals": ["credit_splitting"] if credit_splitting_matches else [],
        }

    @staticmethod
    def _credit_splitting_matches(text):
        normalized = " ".join((text or "").split())
        return [
            match.group(0)
            for pattern in CREDIT_SPLITTING_PATTERNS
            for match in pattern.finditer(normalized)
        ]

    def _disambiguate_cluster(self, cluster, candidates, *, shipment, account, product, lot, excursion):
        by_id = {c["concept_id"]: c for c in candidates}

        def _pick(concept_id, basis):
            if concept_id in by_id:
                chosen = by_id[concept_id]
                return {**chosen, "basis": basis}
            for concept in self.concepts:
                if concept["id"] == concept_id:
                    return {
                        "concept_id": concept["id"],
                        "pref_label": concept["pref_label"],
                        "exact_match": concept["exact_match"],
                        "basis": basis,
                    }
            return {**candidates[0], "basis": basis}

        if cluster == "hold_release":
            if (shipment and shipment.get("shipment_status") == "HELD_FINANCE") or (
                account and account.get("account_status") == "CREDIT_HOLD"
            ):
                return _pick(
                    "ConceptFinanceCreditHold",
                    "KG fact: shipment_status=HELD_FINANCE or account_status=CREDIT_HOLD",
                )
            if lot and lot.get("lot_status") in ("QUARANTINE", "RECALL"):
                return _pick(
                    "ConceptQAQuarantineHold",
                    f"KG fact: lot_status={lot.get('lot_status')}",
                )
            return _pick(candidates[0]["concept_id"], "Unresolved without hold status; requires human review")

        if cluster == "credit_or_writeoff":
            if lot and lot.get("lot_status") == "RECALL":
                return _pick("ConceptRecallRemediationCredit", "KG fact: lot_status=RECALL")
            if shipment and str(shipment.get("subrogation_open", "")).lower() == "true":
                return _pick("ConceptCarrierSubrogation", "KG fact: shipment.subrogation_open=true")
            return _pick("ConceptStandardCreditMemo", "KG fact: no active recall or open subrogation")

        if cluster == "temperature_excursion":
            disp = excursion.get("disposition") if excursion else None
            if disp == "UNVERIFIED_SENSOR_GAP":
                return _pick("ConceptTelemetryGap", "Deterministic sensor check: UNVERIFIED_SENSOR_GAP")
            if disp == "EU_QP_REQUIRED":
                return _pick("ConceptRegionalQPExcursion", "Deterministic excursion + EU jurisdiction: EU_QP_REQUIRED")
            if disp in ("FREEZE_BREACH", "TERMINAL_BREACH"):
                return _pick("ConceptTerminalThermalBreach", f"Deterministic excursion check: {disp}")
            if disp in ("ATMP_QA_REQUIRED", "QA_REVIEW_REQUIRED", "UNVERIFIED_TEMPERATURE_LIMIT", "UNVERIFIED_TELEMETRY"):
                return _pick("ConceptTemperatureReview", f"Deterministic excursion check: {disp}")
            if disp == "WITHIN_STABILITY":
                return _pick("ConceptMinorExcursion", "Deterministic excursion check: WITHIN_STABILITY")
            return _pick(candidates[0]["concept_id"], "Pending sensor telemetry evaluation")

        if cluster == "reroute_or_redirect":
            if product and str(product.get("is_controlled", "")).lower() == "true":
                return _pick("ConceptControlledSubstanceReroute", "KG fact: product.is_controlled=true (SOP-04)")
            return _pick("ConceptStandardCarrierReroute", "KG fact: product is non-controlled")

        return _pick(candidates[0]["concept_id"], "Direct glossary match")

    def validate_against_exports(self, data_dir="client_data"):
        """Week 5 build-time glossary governance: mine ERP enums & verify bindings/citations."""
        import csv as _csv
        import json as _json

        root = Path(data_dir)
        enum_columns = {
            "structured_exports/accounts.csv": ("account_status", "licence_status", "tier"),
            "structured_exports/shipments.csv": ("shipment_status",),
            "structured_exports/inventory_lots.csv": ("lot_status",),
            "structured_exports/products.csv": ("product_class", "regulatory_category", "is_controlled"),
            "structured_exports/staff_authority.csv": ("role", "availability_status"),
        }
        mined = {}
        for rel_path, cols in enum_columns.items():
            full = root / rel_path
            if not full.is_file():
                continue
            with full.open(newline="", encoding="utf-8") as fh:
                for row in _csv.DictReader(fh):
                    for col in cols:
                        val = (row.get(col) or "").strip()
                        if val:
                            mined.setdefault(col, set()).add(val)
        logs_path = root / "structured_exports/temperature_logs.json"
        if logs_path.is_file():
            for row in _json.loads(logs_path.read_text(encoding="utf-8")):
                val = str(row.get("sensor_status", "")).strip()
                if val:
                    mined.setdefault("sensor_status", set()).add(val)

        policy_dir = root / "policies_and_sops"
        current_prefixes = set()
        if policy_dir.is_dir():
            for p in policy_dir.glob("*.md"):
                m = re.match(r"((?:SOP|MEMO)-\d{2,4}(?:-\d{2})?)", p.name, re.IGNORECASE)
                code = m.group(1).upper() if m else p.stem.upper()
                upper = p.name.upper()
                if "SUPERSEDED" not in upper and "ARCHIVED" not in upper:
                    current_prefixes.add(code)

        errors = []
        bindings_checked = 0
        citations_checked = 0
        for concept in self.concepts:
            blob = f"{concept['definition']} {concept['scope_note']}"
            for field, val in re.findall(r"\b([a-z_]+)=([A-Z0-9_]+)\b", blob):
                if field in mined:
                    bindings_checked += 1
                    if val not in mined[field]:
                        errors.append(
                            f"{concept['id']}: ERP binding {field}={val} not found in exports ({sorted(mined[field])})"
                        )
            for cite in set(re.findall(r"\b(?:SOP-\d{2}|MEMO-\d{4}-\d{2})\b", blob)):
                citations_checked += 1
                if cite.upper() not in current_prefixes:
                    errors.append(f"{concept['id']}: citation {cite} does not match any CURRENT policy document")

        return {
            "valid": len(errors) == 0,
            "concepts_checked": len(self.concepts),
            "bindings_checked": bindings_checked,
            "citations_checked": citations_checked,
            "errors": errors,
            "mined_enum_counts": {k: len(v) for k, v in sorted(mined.items())},
        }

    def summary(self):
        return {
            "layer": "L1_GLOSSARY_SKOS",
            "source_file": self.path.name,
            "version": self.version,
            "concept_count": len(self.concepts),
            "clusters": sorted({c["cluster"] for c in self.concepts}),
            "concepts": self.concepts,
        }


class OntologyLayer:
    """Layer 2: OWL/RDFS Ontology blueprint for class inference and SPARQL rule lookup."""

    def __init__(self, ontology_path=None):
        self.path = Path(ontology_path) if ontology_path else Path(__file__).with_name("northstar_ontology.ttl")
        self.graph = Graph().parse(self.path, format="turtle")
        self.version = self._read_version()

    def _read_version(self):
        for value in self.graph.objects(URIRef("https://northstar.example/ontology"), OWL.versionInfo):
            return str(value)
        return "1.0"

    def superclasses(self, class_uri):
        """Return transitive rdfs:subClassOf closure for a class URI."""
        visited = set()
        stack = [class_uri]
        while stack:
            current = stack.pop()
            for parent in self.graph.objects(current, RDFS.subClassOf):
                if parent not in visited:
                    visited.add(parent)
                    stack.append(parent)
        return sorted(str(uri).split("#")[-1] for uri in visited)

    def rules_for_actions(self, action_codes):
        """Query the ontology via SPARQL for all GuardrailRules applying to the actions."""
        if not action_codes:
            return []
        found = {}
        query = """
            PREFIX ns: <https://northstar.example/ontology#>
            SELECT DISTINCT ?rule ?ruleCode ?effect ?shaclMessage ?implementation
                            ?blockedAction ?escalationQueue ?escalationPriority WHERE {
              ?action ns:actionCode ?code .
              { { ?rule ns:appliesTo ?action }
                UNION { ?rule ns:appliesToClass ?class . ?action a ?class } }
              ?rule a ns:GuardrailRule .
              OPTIONAL { ?rule ns:ruleCode ?ruleCode }
              OPTIONAL { ?rule ns:effect ?effect }
              OPTIONAL { ?rule ns:shaclMessage ?shaclMessage }
              OPTIONAL { ?rule ns:implementation ?implementation }
              OPTIONAL { ?rule ns:blockedAction ?blockedAction }
              OPTIONAL { ?rule ns:escalationQueue ?escalationQueue }
              OPTIONAL { ?rule ns:escalationPriority ?escalationPriority }
            }
        """
        for code in sorted(set(action_codes)):
            with SPARQL_LOCK:
                rows = list(self.graph.query(query, initBindings={"code": Literal(code)}))
            for row in rows:
                rule_id = str(row.rule).split("#")[-1]
                entry = found.setdefault(rule_id, {
                    "rule_id": rule_id,
                    "rule_code": str(row.ruleCode) if row.ruleCode else None,
                    "effect": str(row.effect) if row.effect else "",
                    "shacl_message": str(row.shaclMessage) if row.shaclMessage else None,
                    "implementation": str(row.implementation) if row.implementation else "",
                    "blocked_action": str(row.blockedAction) if row.blockedAction else None,
                    "escalation_queue": str(row.escalationQueue) if row.escalationQueue else None,
                    "escalation_priority": str(row.escalationPriority) if row.escalationPriority else None,
                    "triggered_by_actions": [],
                })
                if code not in entry["triggered_by_actions"]:
                    entry["triggered_by_actions"].append(code)
        return [found[key] for key in sorted(found)]

    def infer_context(self, *, actions, shipment=None, account=None, product=None, lot=None):
        """Derive implied classes, regulatory regimes, and applicable rules."""
        inferred_classes = []
        derived_obligations = []

        if product:
            product_class = product.get("product_class", "")
            owl_class = PRODUCT_CLASS_MAP.get(product_class, NS.Product)
            inferred_classes.append({
                "entity": product.get("product_id"),
                "direct_class": str(owl_class).split("#")[-1],
                "superclasses": self.superclasses(owl_class),
            })
            if product_class == "Biologic":
                derived_obligations.append("BIOLOGIC_ZERO_FREEZE_TOLERANCE")
            if product_class == "Gene_Therapy" or product.get("regulatory_category") in ("ATMP-Controlled", "ATMP-Cryo"):
                derived_obligations.append("ATMP_MANDATORY_QA_AND_NO_AUTO_RESHIP")
            if str(product.get("is_controlled", "")).lower() == "true":
                derived_obligations.append("CONTROLLED_SUBSTANCE_LICENCE_AND_VERIFIED_DEST")

        if account:
            jurisdiction = account.get("jurisdiction", "")
            if jurisdiction == "EU":
                derived_obligations.append("EU_GDP_REGIME_10Y_RETENTION")
                if product and product.get("product_class") == "Biologic":
                    derived_obligations.append("EU_GDP_4H_QP_EXCURSION_GATE")
            elif jurisdiction == "IN":
                derived_obligations.append("INDIA_CDSCO_REGIME")
            elif jurisdiction == "US":
                derived_obligations.append("US_FDA_DEA_REGIME")

        if shipment and shipment.get("shipment_status") == "HELD_FINANCE":
            inferred_classes.append({
                "entity": shipment.get("shipment_id"),
                "direct_class": "FinanceCreditHold",
                "superclasses": self.superclasses(NS.FinanceCreditHold),
            })
        if lot and lot.get("lot_status") == "QUARANTINE":
            inferred_classes.append({
                "entity": lot.get("lot_id"),
                "direct_class": "QuarantineHold",
                "superclasses": self.superclasses(NS.QuarantineHold),
            })

        applicable_rules = self.rules_for_actions(actions)
        return {
            "ontology_version": self.version,
            "inferred_classes": inferred_classes,
            "derived_obligations": sorted(set(derived_obligations)),
            "applicable_rule_count": len(applicable_rules),
            "applicable_rules": [
                {
                    "rule_id": r["rule_id"],
                    "rule_code": r["rule_code"],
                    "effect": r["effect"],
                    "blocked_action": r["blocked_action"],
                    "escalation_queue": r["escalation_queue"],
                    "escalation_priority": r["escalation_priority"],
                    "triggered_by_actions": r["triggered_by_actions"],
                }
                for r in applicable_rules
            ],
        }

    def summary(self):
        classes = sorted(str(s).split("#")[-1] for s in self.graph.subjects(RDF.type, OWL.Class))
        rules = sorted(str(s).split("#")[-1] for s in self.graph.subjects(RDF.type, NS.GuardrailRule))
        return {
            "layer": "L2_ONTOLOGY_OWL",
            "source_file": self.path.name,
            "version": self.version,
            "triple_count": len(self.graph),
            "class_count": len(classes),
            "rule_count": len(rules),
            "classes": classes,
        }


class KnowledgeGraphLayer:
    """Layer 3: Populated RDF Knowledge Graph built from Northstar structured exports."""

    def __init__(self, *, accounts, products, shipments, lots, staff, logs):
        self.graph = Graph()
        self.graph.bind("ns", NS)
        self.graph.bind("data", DATA)
        self._populate(
            accounts=accounts,
            products=products,
            shipments=shipments,
            lots=lots,
            staff=staff,
            logs=logs,
        )

    def _populate(self, *, accounts, products, shipments, lots, staff, logs):
        for acc_id, acc in accounts.items():
            node = DATA[f"account/{acc_id}"]
            self.graph.add((node, RDF.type, NS.Account))
            self.graph.add((node, NS.accountStatus, Literal(acc.get("account_status", ""))))
            self.graph.add((node, NS.licenceStatus, Literal(acc.get("licence_status", ""))))
            self.graph.add((node, NS.jurisdiction, Literal(acc.get("jurisdiction", ""))))
            self.graph.add((node, NS.verifiedDestination, Literal(bool(acc.get("verified_ship_to_address")))))
            if acc.get("parent_account_id"):
                self.graph.add((node, NS.parentAccount, DATA[f"account/{acc['parent_account_id']}"]))

        for prd_id, prd in products.items():
            node = DATA[f"product/{prd_id}"]
            self.graph.add((node, RDF.type, NS.Product))
            specific_class = PRODUCT_CLASS_MAP.get(prd.get("product_class", ""))
            if specific_class is not None:
                self.graph.add((node, RDF.type, specific_class))
            self.graph.add((node, NS.regulatoryCategory, Literal(prd.get("regulatory_category", ""))))
            self.graph.add((node, NS.controlled, Literal(str(prd.get("is_controlled", "")).lower() == "true")))

        for lot_id, lot in lots.items():
            node = DATA[f"lot/{lot_id}"]
            self.graph.add((node, RDF.type, NS.InventoryLot))
            self.graph.add((node, NS.lotStatus, Literal(lot.get("lot_status", ""))))
            if lot.get("lot_status") == "QUARANTINE":
                self.graph.add((node, RDF.type, NS.QuarantineHold))

        for log_id, log in logs.items():
            node = DATA[f"sensor/{log_id}"]
            self.graph.add((node, RDF.type, NS.TemperatureLog))
            self.graph.add((node, NS.sensorStatus, Literal(log.get("sensor_status", ""))))

        for stf_id, member in staff.items():
            node = DATA[f"staff/{stf_id}"]
            self.graph.add((node, RDF.type, NS.StaffMember))
            self.graph.add((node, NS.approverActive, Literal(member.get("availability_status", "").upper() == "ACTIVE")))
            if member.get("max_credit_approval_usd"):
                self.graph.add((node, NS.approvalLimit, Literal(Decimal(str(member["max_credit_approval_usd"])))))

        for shp_id, shp in shipments.items():
            node = DATA[f"shipment/{shp_id}"]
            self.graph.add((node, RDF.type, NS.Shipment))
            self.graph.add((node, NS.shipmentStatus, Literal(shp.get("shipment_status", ""))))
            self.graph.add((node, NS.subrogationOpen, Literal(str(shp.get("subrogation_open", "")).lower() == "true")))
            if shp.get("order_value_usd"):
                self.graph.add((node, NS.orderValue, Literal(Decimal(str(shp["order_value_usd"])))))
            if shp.get("shipment_status") == "HELD_FINANCE":
                self.graph.add((node, NS.hasHold, NS.FinanceCreditHold))
            if shp.get("account_id"):
                self.graph.add((node, NS.belongsToAccount, DATA[f"account/{shp['account_id']}"]))
            if shp.get("product_id"):
                self.graph.add((node, NS.containsProduct, DATA[f"product/{shp['product_id']}"]))
            if shp.get("lot_id"):
                self.graph.add((node, NS.usesLot, DATA[f"lot/{shp['lot_id']}"]))
            if shp.get("sensor_log_id"):
                self.graph.add((node, NS.hasTemperatureLog, DATA[f"sensor/{shp['sensor_log_id']}"]))

        self.graph.bind("prov", PROV)
        snapshot_node = DATA["snapshot/2026-12-01"]
        self.graph.add((snapshot_node, RDF.type, PROV.Entity))
        self.graph.add((snapshot_node, PROV.generatedAtTime, Literal("2026-12-01")))
        for acc_id in accounts:
            self.graph.add((DATA[f"account/{acc_id}"], PROV.wasDerivedFrom, Literal("structured_exports/accounts.csv")))
        for prd_id in products:
            self.graph.add((DATA[f"product/{prd_id}"], PROV.wasDerivedFrom, Literal("structured_exports/products.csv")))
        for lot_id in lots:
            self.graph.add((DATA[f"lot/{lot_id}"], PROV.wasDerivedFrom, Literal("structured_exports/inventory_lots.csv")))
        for log_id in logs:
            self.graph.add((DATA[f"sensor/{log_id}"], PROV.wasDerivedFrom, Literal("structured_exports/temperature_logs.json")))
        for stf_id in staff:
            self.graph.add((DATA[f"staff/{stf_id}"], PROV.wasDerivedFrom, Literal("structured_exports/staff_authority.csv")))
        for shp_id in shipments:
            self.graph.add((DATA[f"shipment/{shp_id}"], PROV.wasDerivedFrom, Literal("structured_exports/shipments.csv")))

    def to_graphviz_dot(self, shipment_id=None, account_id=None):
        """Export a shipment/account RDF subgraph as Graphviz DOT for audit visualization."""
        facts = self.query_shipment_facts(shipment_id=shipment_id, account_id=account_id)
        lines = [
            "digraph NorthstarKG {",
            '  rankdir=LR;',
            '  node [shape=box, style="rounded,filled", fillcolor="#F8FAFC", fontname="Helvetica", fontsize=10];',
        ]
        seen_edges = set()
        for t in facts["triples"]:
            subj = str(t["subject"]).replace('"', '\\"')
            pred = str(t["predicate"]).replace('"', '\\"')
            obj = str(t["object"]).replace('"', '\\"')
            edge_key = (subj, pred, obj)
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)
            lines.append(f'  "{subj}" -> "{obj}" [label="{pred}"];')
        lines.append("}")
        return "\n".join(lines)

    def query_shipment_facts(self, shipment_id=None, account_id=None):
        """Return connected RDF triple facts for a shipment/account context."""
        facts = []
        nodes = []
        if shipment_id:
            shp_node = DATA[f"shipment/{shipment_id}"]
            nodes.append(shp_node)
            for pred in (NS.belongsToAccount, NS.containsProduct, NS.usesLot, NS.hasTemperatureLog):
                for obj in self.graph.objects(shp_node, pred):
                    nodes.append(obj)
        elif account_id:
            nodes.append(DATA[f"account/{account_id}"])

        seen = set()
        for node in nodes:
            if node in seen:
                continue
            seen.add(node)
            for p, o in sorted(self.graph.predicate_objects(node), key=lambda pair: (str(pair[0]), str(pair[1]))):
                if isinstance(o, URIRef):
                    obj_value = str(o).replace(str(DATA), "data:").split("#")[-1]
                else:
                    py_val = o.toPython()
                    obj_value = float(py_val) if isinstance(py_val, Decimal) else py_val
                facts.append({
                    "subject": str(node).replace(str(DATA), "data:"),
                    "predicate": str(p).split("#")[-1],
                    "object": obj_value,
                })
        return {
            "entity_count": len(seen),
            "fact_count": len(facts),
            "triples": facts,
        }

    def summary(self):
        counts = {}
        for cls_name, cls_uri in (
            ("accounts", NS.Account),
            ("products", NS.Product),
            ("shipments", NS.Shipment),
            ("lots", NS.InventoryLot),
            ("temperature_logs", NS.TemperatureLog),
            ("staff", NS.StaffMember),
        ):
            counts[cls_name] = sum(1 for _ in self.graph.subjects(RDF.type, cls_uri))
        return {
            "layer": "L3_KNOWLEDGE_GRAPH_RDF",
            "triple_count": len(self.graph),
            "entity_counts": counts,
        }


class RuleGraphLayer:
    """Executable 6-Tier Rule Graph (DAG) loaded from northstar_ontology.ttl.

    Validates DAG acyclicity and tier monotonicity on startup, computes a
    topological + tier-ordered execution plan, propagates short-circuit
    overrides, and derives policy_refs strictly from rules that fired.
    """

    def __init__(self, ontology_path=None):
        self.path = Path(ontology_path) if ontology_path else Path(__file__).with_name("northstar_ontology.ttl")
        self.graph = Graph().parse(self.path, format="turtle")
        self.version = self._read_version()
        self.nodes = {}
        self.edges = []
        self._load_graph()
        self._validate_tier_monotonicity()
        self.execution_order = self._compute_execution_order()

    def _read_version(self):
        for value in self.graph.objects(URIRef("https://northstar.example/ontology"), OWL.versionInfo):
            return str(value)
        return "1.0"

    def _load_graph(self):
        uri_to_code = {}
        for subject in sorted(self.graph.subjects(RDF.type, NS.RuleGraphNode), key=str):
            code = str(self.graph.value(subject, NS.ruleCode) or str(subject).split("#")[-1])
            tier_val = self.graph.value(subject, NS.tier)
            tier = int(tier_val) if tier_val is not None else 6
            effect = str(self.graph.value(subject, NS.effect) or "")
            policies = sorted(str(p) for p in self.graph.objects(subject, NS.citesPolicy))
            uri_to_code[subject] = code
            self.nodes[code] = {
                "node_id": str(subject).split("#")[-1],
                "rule_id": code,
                "tier": tier,
                "effect": effect,
                "policy_refs": policies,
                "short_circuits": [],
                "depends_on": [],
            }

        for subject, code in uri_to_code.items():
            for target in sorted(self.graph.objects(subject, NS.shortCircuits), key=str):
                t_code = uri_to_code.get(target)
                if t_code:
                    self.nodes[code]["short_circuits"].append(t_code)
                    self.edges.append({"from": code, "to": t_code, "relation": "shortCircuits"})
            for dep in sorted(self.graph.objects(subject, NS.dependsOn), key=str):
                d_code = uri_to_code.get(dep)
                if d_code:
                    self.nodes[code]["depends_on"].append(d_code)
                    self.edges.append({"from": d_code, "to": code, "relation": "dependsOn"})

    def _validate_tier_monotonicity(self):
        for edge in self.edges:
            if edge["relation"] == "shortCircuits":
                src_tier = self.nodes[edge["from"]]["tier"]
                dst_tier = self.nodes[edge["to"]]["tier"]
                if not (src_tier < dst_tier):
                    raise ValueError(
                        f"RuleGraph tier-monotonicity violation: {edge['from']} (tier {src_tier}) "
                        f"cannot shortCircuits {edge['to']} (tier {dst_tier})"
                    )

    def _compute_execution_order(self):
        # Directed prerequisites: both dependsOn (prereq -> dependent) and shortCircuits (higher -> lower)
        indegree = {code: 0 for code in self.nodes}
        outgoing = {code: [] for code in self.nodes}
        for edge in self.edges:
            src, dst = edge["from"], edge["to"]
            if dst not in outgoing[src]:
                outgoing[src].append(dst)
                indegree[dst] += 1

        ready = sorted(
            [code for code, deg in indegree.items() if deg == 0],
            key=lambda c: (self.nodes[c]["tier"], c),
        )
        order = []
        while ready:
            current = ready.pop(0)
            order.append(current)
            for nxt in outgoing[current]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    ready.append(nxt)
                    ready.sort(key=lambda c: (self.nodes[c]["tier"], c))

        if len(order) != len(self.nodes):
            raise ValueError("RuleGraph cycle detected in northstar_ontology.ttl")
        return order

    def evaluate(self, evaluators):
        """Execute rule predicates in DAG + tier order with short-circuit propagation."""
        suppressed_by = {}
        node_results = []
        fired_rules = []
        policy_set = set()

        for code in self.execution_order:
            meta = self.nodes[code]
            if code in suppressed_by:
                node_results.append({
                    "rule_id": code,
                    "tier": meta["tier"],
                    "status": "SKIPPED_BY_OVERRIDE",
                    "suppressed_by": suppressed_by[code],
                    "reason": f"Short-circuited by Tier {self.nodes[suppressed_by[code]]['tier']} rule {suppressed_by[code]}.",
                    "policy_refs": [],
                })
                continue

            fn = evaluators.get(code)
            fired, reason = fn() if fn else (False, "No evaluator registered.")
            if fired:
                node_results.append({
                    "rule_id": code,
                    "tier": meta["tier"],
                    "status": "FIRED",
                    "suppressed_by": None,
                    "reason": reason or meta["effect"],
                    "policy_refs": list(meta["policy_refs"]),
                })
                fired_rules.append({
                    "rule_id": code,
                    "tier": meta["tier"],
                    "reason": reason or meta["effect"],
                    "policy_refs": list(meta["policy_refs"]),
                })
                policy_set.update(meta["policy_refs"])
                for target in meta["short_circuits"]:
                    suppressed_by.setdefault(target, code)
            else:
                node_results.append({
                    "rule_id": code,
                    "tier": meta["tier"],
                    "status": "PASSED",
                    "suppressed_by": None,
                    "reason": reason or "Condition not triggered.",
                    "policy_refs": [],
                })

        return {
            "fired_rules": fired_rules,
            "policy_refs": sorted(policy_set),
            "nodes": node_results,
            "edges": list(self.edges),
            "summary": {
                "fired_count": len(fired_rules),
                "skipped_by_override_count": sum(1 for n in node_results if n["status"] == "SKIPPED_BY_OVERRIDE"),
                "passed_count": sum(1 for n in node_results if n["status"] == "PASSED"),
            },
        }

    def graph_spec(self):
        return {
            "layer": "RULE_GRAPH_DAG",
            "source_file": self.path.name,
            "version": self.version,
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "execution_order": list(self.execution_order),
            "nodes": [self.nodes[c] for c in self.execution_order],
            "edges": list(self.edges),
        }
