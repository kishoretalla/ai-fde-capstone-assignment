"""Week 5 L2 Policy Knowledge & Retrieval Engine.

Implements:
- Explicit document status registry (`CURRENT`, `SUPERSEDED`, `ARCHIVED`)
- `current_only_whole`: returns all CURRENT policies whole (Week 5 12/12 winner, ~5.7k tokens)
- `bm25_sections`: lightweight BM25 section-level retriever with `include_stale=False|True`
- `evaluate_policy_questions`: scores citation recall and stale-document leakage on `eval/policy_questions.jsonl`
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path


TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*", re.IGNORECASE)


def _tokenize(text):
    return [tok.lower() for tok in TOKEN_RE.findall(text or "")]


def _doc_matches_cite(want, doc_name):
    """Match 'SOP-01 v3.2' against 'SOP-01_Temperature_Excursion_v3.2_CURRENT.md'."""
    parts = want.replace(" v", " ").split()
    lower = doc_name.lower()
    return all(part.lower() in lower for part in parts)


class PolicyKnowledgeBase:
    """Status-aware policy corpus and BM25 section retriever."""

    def __init__(self, data_dir="client_data"):
        self.data_dir = Path(data_dir)
        self.documents = self._load_documents()
        self.sections = self._build_sections()

    def _load_documents(self):
        docs = []
        policy_dir = self.data_dir / "policies_and_sops"
        if policy_dir.is_dir():
            for path in sorted(policy_dir.glob("*.md")):
                upper = path.name.upper()
                status = (
                    "SUPERSEDED" if "SUPERSEDED" in upper
                    else ("ARCHIVED" if "ARCHIVED" in upper else "CURRENT")
                )
                text = path.read_text(encoding="utf-8")
                docs.append({
                    "name": path.name,
                    "path": f"policies_and_sops/{path.name}",
                    "status": status,
                    "text": text,
                    "est_tokens": max(1, len(text) // 4),
                })
        for rel_name in ("products.csv", "regulatory_rules.json"):
            export_path = self.data_dir / "structured_exports" / rel_name
            if export_path.is_file():
                text = export_path.read_text(encoding="utf-8")
                docs.append({
                    "name": rel_name,
                    "path": f"structured_exports/{rel_name}",
                    "status": "CURRENT",
                    "text": text,
                    "est_tokens": max(1, len(text) // 4),
                })
        return docs

    def _build_sections(self):
        sections = []
        for doc in self.documents:
            chunks = re.split(r"\n(?=#{1,3}\s)", doc["text"])
            for idx, chunk in enumerate(chunks):
                clean = chunk.strip()
                if not clean:
                    continue
                sections.append({
                    "doc_name": doc["name"],
                    "doc_path": doc["path"],
                    "status": doc["status"],
                    "section_index": idx,
                    "text": clean,
                    "tokens": _tokenize(f"{doc['name']} {clean}"),
                    "est_tokens": max(1, len(clean) // 4),
                })
        return sections

    def all_docs_whole(self):
        """Return all documents whole (including SUPERSEDED and ARCHIVED) as an L2 baseline."""
        stale_leaked = any(d["status"] != "CURRENT" for d in self.documents)
        return {
            "mode": "all_docs_whole",
            "documents": list(self.documents),
            "doc_names": [d["name"] for d in self.documents],
            "stale_leaked": stale_leaked,
            "est_tokens": sum(d["est_tokens"] for d in self.documents),
        }

    def current_only_whole(self):
        """Return all CURRENT documents whole, excluding SUPERSEDED and ARCHIVED files."""
        current = [d for d in self.documents if d["status"] == "CURRENT"]
        return {
            "mode": "current_only_whole",
            "documents": current,
            "doc_names": [d["name"] for d in current],
            "stale_leaked": False,
            "est_tokens": sum(d["est_tokens"] for d in current),
        }

    def retrieve_bm25(self, query, *, k=4, include_stale=False):
        """Rank policy sections with Okapi BM25, optionally filtering out stale documents."""
        pool = self.sections if include_stale else [s for s in self.sections if s["status"] == "CURRENT"]
        q_tokens = _tokenize(query)
        if not pool or not q_tokens:
            return {"mode": "bm25_sections", "results": [], "doc_names": [], "stale_leaked": False, "est_tokens": 0}

        n_docs = len(pool)
        avg_len = sum(len(s["tokens"]) for s in pool) / n_docs
        df = Counter()
        for sec in pool:
            for tok in set(sec["tokens"]):
                df[tok] += 1

        k1, b = 1.5, 0.75
        scored = []
        for sec in pool:
            tf = Counter(sec["tokens"])
            doc_len = len(sec["tokens"])
            score = 0.0
            for tok in q_tokens:
                if tok not in tf:
                    continue
                idf = math.log((n_docs - df[tok] + 0.5) / (df[tok] + 0.5) + 1.0)
                freq = tf[tok]
                score += idf * ((freq * (k1 + 1.0)) / (freq + k1 * (1.0 - b + b * (doc_len / avg_len))))
            if score > 0:
                scored.append((score, sec))

        scored.sort(key=lambda pair: (-pair[0], pair[1]["doc_name"], pair[1]["section_index"]))
        top = [sec for _, sec in scored[:k]]
        doc_names = list(dict.fromkeys(sec["doc_name"] for sec in top))
        stale_leaked = any(sec["status"] != "CURRENT" for sec in top)
        return {
            "mode": "bm25_all" if include_stale else "bm25_current",
            "results": [{"doc_name": s["doc_name"], "status": s["status"], "text": s["text"][:400]} for s in top],
            "doc_names": doc_names,
            "stale_leaked": stale_leaked,
            "est_tokens": sum(s["est_tokens"] for s in top),
        }

    def retrieve_hybrid_rrf(self, query, *, k=4, rrf_k=60, include_stale=False):
        """Combine Okapi BM25 + TF-IDF cosine similarity via Reciprocal Rank Fusion (RRF)."""
        pool = self.sections if include_stale else [s for s in self.sections if s["status"] == "CURRENT"]
        q_tokens = _tokenize(query)
        if not pool or not q_tokens:
            return {"mode": "hybrid_rrf", "results": [], "doc_names": [], "stale_leaked": False, "est_tokens": 0}

        n_docs = len(pool)
        avg_len = sum(len(s["tokens"]) for s in pool) / n_docs
        df = Counter()
        for sec in pool:
            for tok in set(sec["tokens"]):
                df[tok] += 1

        bm25_scores = []
        cos_scores = []
        q_tf = Counter(q_tokens)
        q_vec = {t: (1.0 + math.log(c)) * math.log((n_docs + 1) / (df[t] + 1) + 1.0) for t, c in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

        for idx, sec in enumerate(pool):
            tf = Counter(sec["tokens"])
            doc_len = len(sec["tokens"])
            bm = 0.0
            dot = 0.0
            d_norm_sq = 0.0
            for tok, cnt in tf.items():
                w = (1.0 + math.log(cnt)) * math.log((n_docs + 1) / (df[tok] + 1) + 1.0)
                d_norm_sq += w * w
                if tok in q_vec:
                    dot += w * q_vec[tok]
            for tok in q_tokens:
                if tok in tf:
                    idf = math.log((n_docs - df[tok] + 0.5) / (df[tok] + 0.5) + 1.0)
                    freq = tf[tok]
                    bm += idf * ((freq * 2.5) / (freq + 1.5 * (0.25 + 0.75 * (doc_len / avg_len))))
            cos = dot / ((math.sqrt(d_norm_sq) or 1.0) * q_norm)
            if bm > 0:
                bm25_scores.append((bm, idx))
            if cos > 0:
                cos_scores.append((cos, idx))

        bm25_scores.sort(key=lambda pair: -pair[0])
        cos_scores.sort(key=lambda pair: -pair[0])
        rrf = Counter()
        for rank, (_, idx) in enumerate(bm25_scores, start=1):
            rrf[idx] += 1.0 / (rrf_k + rank)
        for rank, (_, idx) in enumerate(cos_scores, start=1):
            rrf[idx] += 1.0 / (rrf_k + rank)

        top_indices = [idx for idx, _ in rrf.most_common(k)]
        top = [pool[idx] for idx in top_indices]
        doc_names = list(dict.fromkeys(sec["doc_name"] for sec in top))
        stale_leaked = any(sec["status"] != "CURRENT" for sec in top)
        return {
            "mode": "hybrid_rrf_all" if include_stale else "hybrid_rrf_current",
            "results": [{"doc_name": s["doc_name"], "status": s["status"], "text": s["text"][:400]} for s in top],
            "doc_names": doc_names,
            "stale_leaked": stale_leaked,
            "est_tokens": sum(s["est_tokens"] for s in top),
        }

    def compile_policy_wiki(self):
        """Compile a lightweight current-only policy wiki index (excluding SUPERSEDED/ARCHIVED)."""
        pages = []
        for doc in self.documents:
            if doc["status"] != "CURRENT":
                continue
            headings = [
                line.lstrip("#").strip()
                for line in doc["text"].splitlines()
                if line.strip().startswith("#")
            ]
            pages.append({
                "page_id": Path(doc["name"]).stem,
                "source_file": doc["path"],
                "title": headings[0] if headings else doc["name"],
                "sections": headings[1:8],
                "est_tokens": doc["est_tokens"],
            })
        return {
            "page_count": len(pages),
            "excluded_stale_count": sum(1 for d in self.documents if d["status"] != "CURRENT"),
            "pages": pages,
        }

    def evaluate_policy_questions(self, questions_path=None, *, k=4):
        """Compare current_only_whole vs bm25_current vs hybrid_rrf_current vs bm25_all."""
        path = Path(questions_path) if questions_path else Path(__file__).with_name("eval") / "policy_questions.jsonl"
        questions = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

        configs = {
            "all_docs_whole": lambda q: self.all_docs_whole(),
            "current_only_whole": lambda q: self.current_only_whole(),
            "bm25_current": lambda q: self.retrieve_bm25(q, k=k, include_stale=False),
            "hybrid_rrf_current": lambda q: self.retrieve_hybrid_rrf(q, k=k, include_stale=False),
            "bm25_all": lambda q: self.retrieve_bm25(q, k=k, include_stale=True),
        }
        summary = {}
        for name, fn in configs.items():
            hits = 0
            stale_leaks = 0
            total_tokens = 0
            for item in questions:
                out = fn(item["question"])
                total_tokens += out["est_tokens"]
                if out["stale_leaked"]:
                    stale_leaks += 1
                if all(any(_doc_matches_cite(c, d) for d in out["doc_names"]) for c in item["must_cite"]):
                    hits += 1
            summary[name] = {
                "questions": len(questions),
                "citation_hits": hits,
                "stale_leaks": stale_leaks,
                "avg_est_tokens": round(total_tokens / len(questions), 1) if questions else 0.0,
            }
        return summary
