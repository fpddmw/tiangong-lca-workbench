"""De-platformed native TIDAS store, bilingual FTS5 search, corpus reader, and stage materializer."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from dataset_checks.projection import array, at
from dataset_checks.references import KINDS, REFERENCE_TYPES, UUID, VERSION, nested_references, reference_body

from .schemas import (
    KIND_TO_CATEGORY,
    TIDAS_CATEGORIES,
    atomic_write_json,
    entity_key_str,
    parse_entity_key_str,
    strip_platform_fields,
)

PAGE_MARKER_RE = re.compile(r"^\[Page\s+(\d+)\]\s*$", re.MULTILINE)
HEADING_OR_TABLE_RE = re.compile(r"^(#{1,4}\s+.+|\|\s*[^|]+.+)$")


def _extract_lang_texts(value: Any) -> dict[str, str]:
    texts: dict[str, str] = {}
    for item in array(value):
        if isinstance(item, dict):
            lang = str(item.get("@xml:lang") or "").strip().lower() or "und"
            txt = str(item.get("#text") or "").strip()
            if txt and lang not in texts:
                texts[lang] = txt
        elif isinstance(item, str) and item.strip() and "und" not in texts:
            texts["und"] = item.strip()
    return texts


def extract_dataset_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract canonical identity, bilingual names, location, QRef, and outgoing refs from native TIDAS."""
    identity, normalized = reference_body(payload)
    if identity is None or normalized is None:
        raise ValueError("Payload is not a valid native TIDAS dataset with UUID and version")
    kind, ident, version = identity
    root_key = next(k for k, meta in KINDS.items() if meta[0] == kind)
    info_key = KINDS[root_key][1]
    body = normalized[root_key]
    info = body.get(info_key) if isinstance(body.get(info_key), dict) else {}
    dsi = info.get("dataSetInformation") if isinstance(info.get("dataSetInformation"), dict) else {}

    name_obj = dsi.get("name")
    names_zh: list[str] = []
    names_en: list[str] = []
    if isinstance(name_obj, dict):
        for seg_key in ("baseName", "treatmentStandardsRoutes", "mixAndLocationTypes", "functionalUnitFlowProperties", "flowProperties"):
            langs = _extract_lang_texts(name_obj.get(seg_key))
            if langs.get("zh"):
                names_zh.append(langs["zh"])
            if langs.get("en"):
                names_en.append(langs["en"])
            if not langs.get("zh") and not langs.get("en") and langs.get("und"):
                names_en.append(langs["und"])
    else:
        for seg_key in ("common:shortName", "common:name"):
            langs = _extract_lang_texts(dsi.get(seg_key))
            if langs.get("zh"):
                names_zh.append(langs["zh"])
            if langs.get("en"):
                names_en.append(langs["en"])
            if not langs.get("zh") and not langs.get("en") and langs.get("und"):
                names_en.append(langs["und"])

    location = ""
    if kind == "process":
        location = str(at(info, "geography", "locationOfOperationSupplyOrProduction", "@location") or "").strip()
    elif kind == "lifecyclemodel":
        location = str(at(info, "geography", "locationOfOperationSupplyOrProduction", "@location") or "").strip()

    qref_internal_ids: list[str] = []
    qref_flow_keys: list[str] = []
    if kind == "process":
        qref = info.get("quantitativeReference") if isinstance(info.get("quantitativeReference"), dict) else {}
        qref_internal_ids = [str(x) for x in array(qref.get("referenceToReferenceFlow")) if x is not None]
        exchanges = array(at(body, "exchanges", "exchange"))
        for ex in exchanges:
            if not isinstance(ex, dict):
                continue
            eid = str(ex.get("@dataSetInternalID") or "")
            if eid in qref_internal_ids:
                ref = ex.get("referenceToFlowDataSet") if isinstance(ex.get("referenceToFlowDataSet"), dict) else {}
                rid, rver = ref.get("@refObjectId"), ref.get("@version")
                if isinstance(rid, str) and UUID.fullmatch(rid) and isinstance(rver, str) and VERSION.fullmatch(rver):
                    qref_flow_keys.append(entity_key_str("flow", rid, rver))

    outgoing: list[dict[str, str]] = []
    seen_out: set[tuple[str, str]] = set()
    for pointer, ref in nested_references(normalized):
        rkind = REFERENCE_TYPES.get(str(ref.get("@type") or "").casefold())
        rid, rver = ref.get("@refObjectId"), ref.get("@version")
        if rkind and isinstance(rid, str) and UUID.fullmatch(rid) and isinstance(rver, str) and VERSION.fullmatch(rver):
            target = entity_key_str(rkind, rid, rver)
            if (target, pointer) not in seen_out:
                seen_out.add((target, pointer))
                outgoing.append({"target_key": target, "pointer": pointer})

    comment_langs = _extract_lang_texts(dsi.get("common:generalComment"))
    comment_text = " ".join(v for v in comment_langs.values() if v)
    return {
        "key": entity_key_str(kind, ident, version),
        "kind": kind,
        "uuid": ident.lower(),
        "version": version,
        "name_en": " | ".join(names_en),
        "name_zh": " | ".join(names_zh),
        "location": location,
        "qref_flow_keys": qref_flow_keys,
        "comment": comment_text,
        "outgoing_refs": outgoing,
        "payload": normalized,
    }


class TidasStore:
    """Neutral filesystem-backed native TIDAS store with SQLite FTS5 bilingual index."""

    def __init__(self, db_dir: Path, *, index_name: str = "_fts_index.sqlite"):
        self.db_dir = Path(db_dir).resolve()
        self.index_path = self.db_dir / index_name

    def iter_dataset_paths(self) -> list[Path]:
        paths: list[Path] = []
        for cat in TIDAS_CATEGORIES:
            cat_dir = self.db_dir / cat
            if cat_dir.is_dir():
                paths.extend(sorted(p for p in cat_dir.glob("*.json") if p.is_file()))
        return paths

    def load_all(self) -> dict[str, dict[str, Any]]:
        """Load all datasets keyed by 'kind/uuid@version' (plus absolute path)."""
        records: dict[str, dict[str, Any]] = {}
        for path in self.iter_dataset_paths():
            raw = json.loads(path.read_text(encoding="utf-8"))
            summary = extract_dataset_summary(raw)
            summary["path"] = str(path)
            records[summary["key"]] = summary
        return records

    def rebuild_index(self) -> dict[str, int]:
        """Rebuild local SQLite FTS5 index from on-disk native TIDAS JSON files."""
        self.db_dir.mkdir(parents=True, exist_ok=True)
        records = self.load_all()
        if self.index_path.exists():
            self.index_path.unlink()
        conn = sqlite3.connect(self.index_path)
        try:
            conn.execute(
                "CREATE TABLE entities ("
                "key TEXT PRIMARY KEY, kind TEXT, uuid TEXT, version TEXT, "
                "name_en TEXT, name_zh TEXT, location TEXT, qref_flows TEXT, path TEXT)"
            )
            conn.execute(
                "CREATE TABLE edges (src_key TEXT, target_key TEXT, pointer TEXT)"
            )
            conn.execute(
                "CREATE INDEX idx_edges_src ON edges(src_key)"
            )
            conn.execute(
                "CREATE INDEX idx_edges_tgt ON edges(target_key)"
            )
            conn.execute(
                "CREATE VIRTUAL TABLE entities_fts USING fts5("
                "key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61')"
            )
            for key, rec in records.items():
                conn.execute(
                    "INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        rec["kind"],
                        rec["uuid"],
                        rec["version"],
                        rec["name_en"],
                        rec["name_zh"],
                        rec["location"],
                        json.dumps(rec["qref_flow_keys"]),
                        rec["path"],
                    ),
                )
                search_blob = " ".join(
                    p for p in (rec["uuid"], rec["name_en"], rec["name_zh"], rec["location"], rec["comment"]) if p
                )
                conn.execute("INSERT INTO entities_fts VALUES (?, ?, ?)", (key, rec["kind"], search_blob))
                for edge in rec["outgoing_refs"]:
                    conn.execute("INSERT INTO edges VALUES (?, ?, ?)", (key, edge["target_key"], edge["pointer"]))
            conn.commit()
        finally:
            conn.close()
        return {"indexed": len(records)}

    def _ensure_index(self) -> None:
        if not self.index_path.is_file():
            self.rebuild_index()

    def search(self, query: str, *, kind: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        self._ensure_index()
        tokens = [t for t in re.split(r"\s+", query.strip()) if t]
        if not tokens:
            return self.list_entities(kind=kind, limit=limit)
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            # FTS5 query quoting each token cleanly for mixed punctuation/hyphens
            fts_expr = " ".join('"' + tok.replace('"', '""') + '"*' for tok in tokens)
            sql = (
                "SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows "
                "FROM entities_fts f JOIN entities e ON f.key = e.key "
                "WHERE entities_fts MATCH ?"
            )
            params: list[Any] = [fts_expr]
            if kind:
                sql += " AND e.kind = ?"
                params.append(kind.lower())
            sql += " ORDER BY bm25(entities_fts) LIMIT ?"
            params.append(int(limit))
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if not rows:
                # Deterministic LIKE fallback for CJK substring matching when unicode61 tokenizes words
                like_clauses = ["(e.name_zh LIKE ? OR e.name_en LIKE ? OR e.uuid LIKE ? OR e.location LIKE ?)"]
                like_params: list[Any] = []
                for tok in tokens:
                    pat = f"%{tok}%"
                    like_params.extend([pat, pat, pat, pat])
                sql2 = (
                    "SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows "
                    "FROM entities e WHERE " + " AND ".join(like_clauses * len(tokens))
                )
                if kind:
                    sql2 += " AND e.kind = ?"
                    like_params.append(kind.lower())
                sql2 += " ORDER BY e.key LIMIT ?"
                like_params.append(int(limit))
                rows = conn.execute(sql2, like_params).fetchall()
            return [
                {
                    "key": r["key"],
                    "kind": r["kind"],
                    "uuid": r["uuid"],
                    "version": r["version"],
                    "name_en": r["name_en"],
                    "name_zh": r["name_zh"],
                    "location": r["location"],
                    "qref_flow_keys": json.loads(r["qref_flows"]),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def list_entities(self, *, kind: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        self._ensure_index()
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            sql = "SELECT key, kind, uuid, version, name_en, name_zh, location, qref_flows FROM entities"
            params: list[Any] = []
            if kind:
                sql += " WHERE kind = ?"
                params.append(kind.lower())
            sql += " ORDER BY key LIMIT ?"
            params.append(int(limit))
            rows = conn.execute(sql, params).fetchall()
            return [
                {
                    "key": r["key"],
                    "kind": r["kind"],
                    "uuid": r["uuid"],
                    "version": r["version"],
                    "name_en": r["name_en"],
                    "name_zh": r["name_zh"],
                    "location": r["location"],
                    "qref_flow_keys": json.loads(r["qref_flows"]),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def get(self, kind: str, uuid_val: str, version: str | None = None) -> dict[str, Any]:
        self._ensure_index()
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            if version:
                row = conn.execute(
                    "SELECT path FROM entities WHERE kind = ? AND uuid = ? AND version = ?",
                    (kind.lower(), uuid_val.lower(), version),
                ).fetchone()
            else:
                rows = conn.execute(
                    "SELECT version, path FROM entities WHERE kind = ? AND uuid = ? ORDER BY version DESC",
                    (kind.lower(), uuid_val.lower()),
                ).fetchall()
                row = rows[0] if rows else None
            if row is None:
                raise KeyError(f"Dataset not found: {kind}/{uuid_val}@{version or '*'}")
            return json.loads(Path(row["path"]).read_text(encoding="utf-8"))
        finally:
            conn.close()

    def trace_refs(self, kind: str, uuid_val: str, version: str) -> dict[str, Any]:
        self._ensure_index()
        key = entity_key_str(kind, uuid_val, version)
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            out_rows = conn.execute("SELECT target_key, pointer FROM edges WHERE src_key = ? ORDER BY target_key", (key,)).fetchall()
            in_rows = conn.execute("SELECT src_key, pointer FROM edges WHERE target_key = ? ORDER BY src_key", (key,)).fetchall()
            return {
                "key": key,
                "outgoing": [{"target_key": r["target_key"], "pointer": r["pointer"]} for r in out_rows],
                "incoming": [{"src_key": r["src_key"], "pointer": r["pointer"]} for r in in_rows],
            }
        finally:
            conn.close()

    def put_dataset(self, payload: dict[str, Any], *, strip_platform: bool = True) -> dict[str, str]:
        cleaned = strip_platform_fields(payload) if strip_platform else payload
        summary = extract_dataset_summary(cleaned)
        cat = KIND_TO_CATEGORY[summary["kind"]]
        dest = self.db_dir / cat / f"{summary['uuid']}_{summary['version']}.json"
        digest = atomic_write_json(dest, summary["payload"])
        self.rebuild_index()
        return {"key": summary["key"], "path": str(dest), "sha256": digest}


class CorpusStore:
    """Neutral page-anchored evidence corpus store backed by SQLite FTS5."""

    def __init__(self, corpus_dir: Path):
        self.corpus_dir = Path(corpus_dir).resolve()
        self.docs_dir = self.corpus_dir / "docs"
        self.catalog_path = self.corpus_dir / "catalog.json"
        self.index_path = self.corpus_dir / "_corpus_fts.sqlite"

    @staticmethod
    def split_pages(text: str) -> dict[int, str]:
        """Parse `[Page N]` markers into 1-based page dict (falls back to page 1)."""
        matches = list(PAGE_MARKER_RE.finditer(text))
        if not matches:
            return {1: text.strip()} if text.strip() else {}
        pages: dict[int, str] = {}
        for idx, m in enumerate(matches):
            pnum = int(m.group(1))
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            pages[pnum] = text[start:end].strip()
        return pages

    def load_catalog(self) -> dict[str, dict[str, Any]]:
        if not self.catalog_path.is_file():
            return {}
        data = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        docs = data.get("documents", []) if isinstance(data, dict) else data
        return {str(d["doc_id"]): dict(d) for d in docs if isinstance(d, dict) and d.get("doc_id")}

    def rebuild_index(self) -> dict[str, int]:
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        catalog = self.load_catalog()
        if self.index_path.exists():
            self.index_path.unlink()
        conn = sqlite3.connect(self.index_path)
        page_count = 0
        try:
            conn.execute(
                "CREATE TABLE pages (doc_id TEXT, page INTEGER, title TEXT, sector TEXT, content TEXT, "
                "PRIMARY KEY (doc_id, page))"
            )
            conn.execute(
                "CREATE VIRTUAL TABLE pages_fts USING fts5("
                "doc_id UNINDEXED, page UNINDEXED, title, content, tokenize='unicode61')"
            )
            for md_path in sorted(self.docs_dir.glob("*.md")):
                doc_id = md_path.stem
                meta = catalog.get(doc_id, {})
                title = str(meta.get("title") or doc_id)
                sector = str(meta.get("sector") or "")
                pages = self.split_pages(md_path.read_text(encoding="utf-8"))
                for pnum, content in sorted(pages.items()):
                    conn.execute(
                        "INSERT INTO pages VALUES (?, ?, ?, ?, ?)",
                        (doc_id, pnum, title, sector, content),
                    )
                    conn.execute(
                        "INSERT INTO pages_fts VALUES (?, ?, ?, ?)",
                        (doc_id, str(pnum), title, content),
                    )
                    page_count += 1
            conn.commit()
        finally:
            conn.close()
        return {"pages_indexed": page_count}

    def _ensure_index(self) -> None:
        if not self.index_path.is_file():
            self.rebuild_index()

    def list_docs(self) -> list[dict[str, Any]]:
        self._ensure_index()
        catalog = self.load_catalog()
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT doc_id, title, sector, COUNT(*) AS num_pages FROM pages GROUP BY doc_id ORDER BY doc_id"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                meta = catalog.get(r["doc_id"], {})
                out.append(
                    {
                        "doc_id": r["doc_id"],
                        "title": r["title"],
                        "sector": r["sector"],
                        "doc_genre": meta.get("doc_genre", ""),
                        "num_pages": r["num_pages"],
                    }
                )
            return out
        finally:
            conn.close()

    def search(self, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
        self._ensure_index()
        tokens = [t for t in re.split(r"\s+", query.strip()) if t]
        if not tokens:
            return []
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            fts_expr = " ".join('"' + tok.replace('"', '""') + '"*' for tok in tokens)
            try:
                rows = conn.execute(
                    "SELECT p.doc_id, p.page, p.title, substr(p.content, 1, 240) AS snippet "
                    "FROM pages_fts f JOIN pages p ON f.doc_id = p.doc_id AND CAST(f.page AS INTEGER) = p.page "
                    "WHERE pages_fts MATCH ? ORDER BY bm25(pages_fts) LIMIT ?",
                    (fts_expr, int(limit)),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if not rows:
                clauses = " AND ".join("(p.title LIKE ? OR p.content LIKE ?)" for _ in tokens)
                params: list[Any] = []
                for tok in tokens:
                    pat = f"%{tok}%"
                    params.extend([pat, pat])
                params.append(int(limit))
                rows = conn.execute(
                    f"SELECT p.doc_id, p.page, p.title, substr(p.content, 1, 240) AS snippet "
                    f"FROM pages p WHERE {clauses} ORDER BY p.doc_id, p.page LIMIT ?",
                    params,
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_toc(self, doc_id: str) -> dict[str, Any]:
        self._ensure_index()
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT page, content FROM pages WHERE doc_id = ? ORDER BY page", (doc_id,)
            ).fetchall()
            if not rows:
                raise KeyError(f"Document not found: {doc_id}")
            toc_entries = []
            for r in rows:
                markers = [
                    line.strip()[:120]
                    for line in r["content"].splitlines()
                    if HEADING_OR_TABLE_RE.match(line.strip())
                ]
                toc_entries.append({"page": r["page"], "highlights": markers[:10]})
            return {"doc_id": doc_id, "pages": toc_entries}
        finally:
            conn.close()

    def read_page(self, doc_id: str, page: int) -> dict[str, Any]:
        self._ensure_index()
        conn = sqlite3.connect(self.index_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT title, content FROM pages WHERE doc_id = ? AND page = ?",
                (doc_id, int(page)),
            ).fetchone()
            if row is None:
                raise KeyError(f"Document page not found: {doc_id} page={page}")
            return {"doc_id": doc_id, "page": int(page), "title": row["title"], "content": row["content"]}
        finally:
            conn.close()

    def has_page(self, doc_id: str, page: int) -> bool:
        self._ensure_index()
        conn = sqlite3.connect(self.index_path)
        try:
            row = conn.execute(
                "SELECT 1 FROM pages WHERE doc_id = ? AND page = ?", (doc_id, int(page))
            ).fetchone()
            return row is not None
        finally:
            conn.close()


def materialize_stage_workspace(
    stage_root: Path,
    *,
    source_db_dir: Path,
    source_corpus_dir: Path,
    visible_doc_ids: tuple[str, ...] | list[str] | None,
    goal_payload: dict[str, Any],
    gated_writes: bool,
) -> dict[str, Path]:
    """Physically materialize ONLY stage-visible D_{t-1} and E_t into an isolated stage directory."""
    stage_root = Path(stage_root).resolve()
    if stage_root.exists():
        shutil.rmtree(stage_root)
    db_dir = stage_root / "db"
    corpus_dir = stage_root / "corpus"
    staging_dir = stage_root / "staging"
    receipts_dir = stage_root / "receipts"
    packets_dir = stage_root / "packets"
    for d in (db_dir, corpus_dir / "docs", staging_dir, receipts_dir, packets_dir):
        d.mkdir(parents=True, exist_ok=True)

    src_store = TidasStore(source_db_dir)
    dst_store = TidasStore(db_dir)
    for key, rec in src_store.load_all().items():
        kind, ident, ver = parse_entity_key_str(key)
        cat = KIND_TO_CATEGORY[kind]
        atomic_write_json(db_dir / cat / f"{ident}_{ver}.json", strip_platform_fields(rec["payload"]))
    dst_store.rebuild_index()

    src_corpus = CorpusStore(source_corpus_dir)
    src_catalog = src_corpus.load_catalog()
    visible_docs_meta: list[dict[str, Any]] = []
    allowed_ids = None if visible_doc_ids is None else set(visible_doc_ids)
    for md_path in sorted((Path(source_corpus_dir) / "docs").glob("*.md")):
        doc_id = md_path.stem
        if allowed_ids is not None and doc_id not in allowed_ids:
            continue
        shutil.copyfile(md_path, corpus_dir / "docs" / md_path.name)
        meta = dict(src_catalog.get(doc_id) or {"doc_id": doc_id, "title": doc_id})
        visible_docs_meta.append(meta)
    atomic_write_json(corpus_dir / "catalog.json", {"documents": visible_docs_meta})
    CorpusStore(corpus_dir).rebuild_index()

    atomic_write_json(stage_root / "public_goal.json", goal_payload)
    mode_path = stage_root / ".bench_mode.json"
    atomic_write_json(mode_path, {"gated_writes": bool(gated_writes)})
    return {
        "stage_root": stage_root,
        "db_dir": db_dir,
        "corpus_dir": corpus_dir,
        "staging_dir": staging_dir,
        "receipts_dir": receipts_dir,
        "packets_dir": packets_dir,
        "goal_path": stage_root / "public_goal.json",
        "mode_path": mode_path,
    }


__all__ = [
    "CorpusStore",
    "TidasStore",
    "extract_dataset_summary",
    "materialize_stage_workspace",
]
