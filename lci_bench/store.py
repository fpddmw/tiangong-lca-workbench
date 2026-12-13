"""De-platformed native TIDAS store, bilingual FTS5 search, corpus reader, and stage materializer."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import os
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from lci_bench.checks.references import KINDS, REFERENCE_TYPES, UUID, VERSION, nested_references, reference_body

from .schemas import (
    KIND_TO_CATEGORY,
    TIDAS_CATEGORIES,
    WRITABLE_CATEGORIES,
    array,
    at,
    atomic_write_json,
    canonical_json_bytes,
    entity_key_str,
    parse_entity_key_str,
    sha256_bytes,
    strip_platform_fields,
)

_STAGE_STATE = ("CASE WHEN EXISTS (SELECT 1 FROM stage_before.entities b "
                "WHERE b.key = e.key AND b.payload_sha256 = e.payload_sha256) THEN 100 ELSE 0 END")

PAGE_MARKER_RE = re.compile(r"^\[Page\s+(\d+)\]\s*$", re.MULTILINE)
INNER_PAGE_MARKER_RE = re.compile(
    r"^(?:={2,}\s*(?:PDF\s+)?Page\s+(\d+)\s*={2,}"
    r"|-{2,}\s*(?:PDF\s+)?Page\s+(\d+)\s*-{2,}"
    r"|#{1,6}\s*(?:PDF\s+)?Page\s+(\d+)\b.*"
    r"|PDF\s+p\.\s*(\d+))\s*$",
    re.MULTILINE | re.IGNORECASE,
)
_TRIVIAL_PREAMBLE_RE = re.compile(r"^pages?\s+\d+\s*$", re.IGNORECASE)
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
    """Neutral filesystem-backed native TIDAS store with SQLite FTS5 bilingual index (supports _fts_index.sqlite & lci_store.sqlite)."""

    def __init__(self, db_dir: Path, *, index_name: str = "_fts_index.sqlite", before_index: Path | None = None):
        self.db_dir = Path(db_dir).resolve()
        cow_db = self.db_dir / "lci_store.sqlite"
        if index_name == "_fts_index.sqlite" and cow_db.is_file():
            self._uses_cow_sqlite = True
            self.index_path = cow_db
        else:
            self._uses_cow_sqlite = False
            self.index_path = self.db_dir / index_name
        self.before_index = before_index
        self._state_sql = _STAGE_STATE if before_index is not None else "NULL"
        if before_index is not None and (not self._uses_cow_sqlite or not before_index.is_file()):
            raise ValueError("Computing stateCode requires the live CoW index and the stage baseline index")

    def _open_index_readonly(self) -> sqlite3.Connection:
        self._ensure_index()
        if os.access(self.index_path, os.W_OK) and os.access(self.index_path.parent, os.W_OK):
            conn = sqlite3.connect(f"{self.index_path.as_uri()}?mode=ro", uri=True)
            conn.execute("PRAGMA query_only=ON")
        else:
            conn = sqlite3.connect(f"file:{self.index_path}?immutable=1", uri=True)
        conn.row_factory = sqlite3.Row
        if self.before_index is not None:
            try:
                conn.execute("ATTACH DATABASE ? AS stage_before", (self.before_index.as_uri() + "?mode=ro",))
            except sqlite3.Error:
                conn.close()
                raise
        return conn

    @contextmanager
    def read_states(self, kind: str, *, limit: int, states: list[int]):
        """Stream indexed state and grouping fields from one read-only snapshot."""
        if not self._uses_cow_sqlite:
            raise ValueError("Payload streaming requires the CoW SQLite store")
        where, params = self._state_filter(states)
        with closing(self._open_index_readonly()) as conn:
            yield conn.execute(
                f"SELECT e.kind, e.version, e.location, {self._state_sql} AS stateCode "
                f"FROM entities e WHERE e.kind = ?{where} ORDER BY e.key LIMIT ?", (kind, *params, limit),
            )

    def _state_filter(self, states: list[int]) -> tuple[str, list[int]]:
        if not states:
            return "", []
        if self.before_index is None:
            raise ValueError("State filtering requires the stage baseline index")
        return f" AND ({self._state_sql}) IN ({', '.join('?' for _ in states)})", states

    def dataset_state(self, key: str) -> int | None:
        with closing(self._open_index_readonly()) as conn:
            result = conn.execute(f"SELECT {self._state_sql} FROM entities e WHERE e.key = ?", (key,)).fetchone()
            return result[0] if result else None

    def has_stage_changes(self) -> bool:
        where, states = self._state_filter([0])
        with closing(self._open_index_readonly()) as conn:
            return conn.execute(f"SELECT 1 FROM entities e WHERE 1=1{where} LIMIT 1", states).fetchone() is not None

    def iter_dataset_paths(self) -> list[Path]:
        paths: list[Path] = []
        for cat in TIDAS_CATEGORIES:
            cat_dir = self.db_dir / cat
            if cat_dir.is_dir():
                paths.extend(sorted(p for p in cat_dir.glob("*.json") if p.is_file()))
        return paths

    def load_all(self) -> dict[str, dict[str, Any]]:
        """Load all datasets keyed by 'kind/uuid@version' (plus path)."""
        if self._uses_cow_sqlite:
            conn = self._open_index_readonly()
            try:
                rows = conn.execute(
                    "SELECT p.key, p.payload_json, e.rel_path FROM payloads p JOIN entities e ON p.key = e.key"
                ).fetchall()
                records: dict[str, dict[str, Any]] = {}
                for r in rows:
                    summary = extract_dataset_summary(json.loads(r["payload_json"]))
                    summary["path"] = str(self.db_dir / r["rel_path"])
                    records[summary["key"]] = summary
                return records
            finally:
                conn.close()
        records: dict[str, dict[str, Any]] = {}
        for path in self.iter_dataset_paths():
            raw = json.loads(path.read_text(encoding="utf-8"))
            summary = extract_dataset_summary(raw)
            summary["path"] = str(path)
            records[summary["key"]] = summary
        return records

    def rebuild_index(self) -> dict[str, int]:
        """Rebuild local SQLite FTS5 index from on-disk native TIDAS JSON files."""
        if self._uses_cow_sqlite:
            raise RuntimeError(
                "TidasStore.rebuild_index() cannot overwrite lci_store.sqlite; use sandbox_store commit/rollback."
            )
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

    def search(self, query: str, *, kind: str | None = None, limit: int = 20,
               state: int | None = None) -> list[dict[str, Any]]:
        tokens = [t for t in re.split(r"\s+", query.strip()) if t]
        if not tokens:
            return self.list_entities(kind=kind, limit=limit, state=state)
        where, states = self._state_filter([] if state is None else [state])
        conn = self._open_index_readonly()
        try:
            # FTS5 query quoting each token cleanly for mixed punctuation/hyphens
            fts_expr = " ".join('"' + tok.replace('"', '""') + '"*' for tok in tokens)
            sql = (
                f"SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows, {self._state_sql} AS stateCode "
                "FROM entities_fts f JOIN entities e ON f.key = e.key "
                "WHERE entities_fts MATCH ?"
            )
            params: list[Any] = [fts_expr]
            if kind:
                sql += " AND e.kind = ?"
                params.append(kind.lower())
            sql += where + " ORDER BY bm25(entities_fts) LIMIT ?"
            params.extend([*states, int(limit)])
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
                    f"SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows, {self._state_sql} AS stateCode "
                    "FROM entities e WHERE " + " AND ".join(like_clauses * len(tokens))
                )
                if kind:
                    sql2 += " AND e.kind = ?"
                    like_params.append(kind.lower())
                sql2 += where + " ORDER BY e.key LIMIT ?"
                like_params.extend([*states, int(limit)])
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
                    **({"stateCode": r["stateCode"]} if self.before_index is not None else {}),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def list_entities(self, *, kind: str | None = None, limit: int = 200,
                      state: int | None = None) -> list[dict[str, Any]]:
        where, states = self._state_filter([] if state is None else [state])
        conn = self._open_index_readonly()
        try:
            sql = (f"SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows, "
                   f"{self._state_sql} AS stateCode FROM entities e WHERE 1=1")
            params: list[Any] = []
            if kind:
                sql += " AND e.kind = ?"
                params.append(kind.lower())
            sql += where + " ORDER BY e.key LIMIT ?"
            params.extend([*states, int(limit)])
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
                    **({"stateCode": r["stateCode"]} if self.before_index is not None else {}),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def get(self, kind: str, uuid_val: str, version: str | None = None) -> dict[str, Any]:
        conn = self._open_index_readonly()
        try:
            if self._uses_cow_sqlite:
                if version:
                    row = conn.execute(
                        "SELECT payload_json FROM payloads WHERE kind = ? AND uuid = ? AND version = ?",
                        (kind.lower(), uuid_val.lower(), version),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT payload_json FROM payloads WHERE kind = ? AND uuid = ? ORDER BY version DESC LIMIT 1",
                        (kind.lower(), uuid_val.lower()),
                    ).fetchone()
                if row is None:
                    if version and kind.lower() in KIND_TO_CATEGORY and UUID.fullmatch(uuid_val) and VERSION.fullmatch(version):
                        native = self.db_dir / KIND_TO_CATEGORY[kind.lower()] / f"{uuid_val.lower()}_{version}.json"
                        if native.is_file():
                            return json.loads(native.read_text(encoding="utf-8"))
                    raise KeyError(f"Dataset not found: {kind}/{uuid_val}@{version or '*'}")
                return json.loads(row["payload_json"])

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

    def latest_version(self, kind: str, ident: str) -> str | None:
        conn = self._open_index_readonly()
        try:
            row = conn.execute(
                "SELECT MAX(version) FROM entities WHERE kind = ? AND uuid = ?", (kind, ident)
            ).fetchone()
            return row[0]
        finally:
            conn.close()

    def get_payload_sha256(self, kind: str, uuid_val: str, version: str) -> str | None:
        """Return canonical SHA-256 of an entity if present in this store, else None."""
        try:
            payload = self.get(kind, uuid_val, version)
        except KeyError:
            return None
        return sha256_bytes(canonical_json_bytes(payload))

    def dependency_facts(
        self, key: str, conn: sqlite3.Connection | None = None,
    ) -> tuple[str | None, str | None]:
        """Return the exact dependency payload hash and the latest installed version."""
        kind, ident, version = parse_entity_key_str(key)
        if conn is None:
            from contextlib import closing

            with closing(self._open_index_readonly()) as read_conn:
                return self.dependency_facts(key, read_conn)
        if self._uses_cow_sqlite:
            indexed = conn.execute("SELECT payload_sha256 FROM entities WHERE key = ?", (key,)).fetchone()
            digest = indexed[0] if indexed is not None else None
        else:
            digest = self.get_payload_sha256(kind, ident, version)
        indexed_latest = conn.execute(
            "SELECT MAX(version) FROM entities WHERE kind = ? AND uuid = ?", (kind, ident),
        ).fetchone()[0]
        native_dir = self.db_dir / KIND_TO_CATEGORY[kind]
        versions = [indexed_latest] if indexed_latest is not None else []
        for path in native_dir.glob(f"{ident}_*.json"):
            native_version = path.stem.removeprefix(f"{ident}_")
            if not VERSION.fullmatch(native_version):
                continue
            versions.append(native_version)
            if native_version == version:
                record = extract_dataset_summary(json.loads(path.read_text(encoding="utf-8")))
                actual = sha256_bytes(canonical_json_bytes(record["payload"]))
                if path.is_symlink() or record["key"] != key or (digest is not None and digest != actual):
                    raise ValueError(f"Invalid native dependency payload: {key}")
                digest = actual
        return digest, max(versions, default=None)

    def has_contacts(self, conn: sqlite3.Connection | None = None) -> bool:
        if conn is None:
            return bool(self.list_entities(kind="contact", limit=1)) or self._has_native_contacts()
        return bool(conn.execute("SELECT 1 FROM entities WHERE kind = 'contact' LIMIT 1").fetchone()) or self._has_native_contacts()

    def _has_native_contacts(self) -> bool:
        return any(path.is_file() for path in (self.db_dir / KIND_TO_CATEGORY["contact"]).glob("*.json"))

    def trace_refs(self, kind: str, uuid_val: str, version: str) -> dict[str, Any]:
        key = entity_key_str(kind, uuid_val, version)
        conn = self._open_index_readonly()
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
        rel_path = f"{cat}/{summary['uuid']}_{summary['version']}.json"
        dest = self.db_dir / rel_path
        if self._uses_cow_sqlite:
            from sandbox_store.cow_sandbox import _open_sqlite_rw, _upsert_record_sql, cow_store_lock
            from .schemas import atomic_write_bytes

            with cow_store_lock(self.db_dir, exclusive=True):
                old = dest.read_bytes() if dest.is_file() else None
                conn = _open_sqlite_rw(self.index_path)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    _upsert_record_sql(conn, summary, rel_path)
                    digest = atomic_write_json(dest, summary["payload"])
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    if old is None:
                        dest.unlink(missing_ok=True)
                    else:
                        atomic_write_bytes(dest, old)
                    raise
                finally:
                    conn.close()
        else:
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
        """Parse `[Page N]`, `=== PAGE N ===`, `--- PAGE N ---`, `# Page N`, or `\\f` boundaries."""
        brackets = list(PAGE_MARKER_RE.finditer(text))
        if len(brackets) >= 2:
            pages: dict[int, str] = {}
            for idx, m in enumerate(brackets):
                pnum = int(m.group(1))
                start = m.end()
                end = brackets[idx + 1].start() if idx + 1 < len(brackets) else len(text)
                chunk = text[start:end].strip()
                pages[pnum] = f"{pages[pnum]}\n\n{chunk}".strip() if pnum in pages else chunk
            return pages

        body = PAGE_MARKER_RE.sub("", text, count=1).lstrip("\r\n") if len(brackets) == 1 else text
        inner = list(INNER_PAGE_MARKER_RE.finditer(body))
        if len(inner) >= 2 or (len(inner) == 1 and "\f" not in body):
            pages = {}
            preamble = body[: inner[0].start()].strip()
            for idx, m in enumerate(inner):
                pnum = int(next(g for g in m.groups() if g is not None))
                start = m.end()
                end = inner[idx + 1].start() if idx + 1 < len(inner) else len(body)
                chunk = body[start:end].strip()
                if idx == 0 and preamble and not _TRIVIAL_PREAMBLE_RE.fullmatch(preamble):
                    chunk = f"{preamble}\n\n{chunk}".strip() if chunk else preamble
                pages[pnum] = f"{pages[pnum]}\n\n{chunk}".strip() if pnum in pages else chunk
            return pages

        if "\f" in body:
            raw_chunks = body.split("\f")
            while len(raw_chunks) > 1 and not raw_chunks[-1].strip():
                raw_chunks.pop()
            pages = {idx + 1: chunk.strip() for idx, chunk in enumerate(raw_chunks)}
            if any(pages.values()):
                return pages

        if len(brackets) == 1:
            pnum = int(brackets[0].group(1))
            chunk = text[brackets[0].end() :].strip()
            return {pnum: chunk} if chunk else {}

        return {1: text.strip()} if text.strip() else {}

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


def resolve_visible_corpus_config(config: dict[str, Any] | Path) -> dict[str, Any]:
    """Parse `lci-bench.visible-corpus-config.v2` (or legacy list wrapper) into normalized mount policy."""
    if isinstance(config, Path):
        doc = json.loads(Path(config).resolve().read_text(encoding="utf-8"))
    elif isinstance(config, dict):
        doc = dict(config)
    else:
        raise TypeError(f"visible_corpus_config must be a dict or Path, got {type(config)!r}")

    corpus_mode = str(doc.get("corpus_mode") or "whitelist").strip()
    mount_clean = bool(doc.get("mount_clean_background_pool", False))
    excluded = tuple(str(x).strip() for x in (doc.get("excluded_future_or_leaked_doc_ids") or ()) if str(x).strip())
    stage_local = tuple(
        str(x).strip()
        for x in (doc.get("stage_local_corpus_doc_ids") or doc.get("visible_doc_ids") or ())
        if str(x).strip()
    )
    return {
        "schema": str(doc.get("schema") or "lci-bench.visible-corpus-config.v2"),
        "corpus_mode": corpus_mode,
        "mount_clean_background_pool": mount_clean,
        "excluded_future_or_leaked_doc_ids": excluded,
        "stage_local_corpus_doc_ids": stage_local,
    }


def _collect_corpus_candidates(source_dir: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Collect (doc_id -> (md_path, catalog_meta)) from a corpus (`docs/` + `catalog.json`) or `parsed/` tree."""
    source_dir = Path(source_dir).resolve()
    candidates: dict[str, tuple[Path, dict[str, Any]]] = {}
    catalog = CorpusStore(source_dir).load_catalog()

    docs_dir = source_dir / "docs"
    if docs_dir.is_dir():
        for md_path in sorted(docs_dir.glob("*.md")):
            doc_id = md_path.stem
            meta = dict(catalog.get(doc_id) or {"doc_id": doc_id, "title": doc_id})
            candidates[doc_id] = (md_path, meta)

    parsed_dir = source_dir / "parsed"
    if parsed_dir.is_dir():
        for md_path in sorted(parsed_dir.glob("*.md")):
            stem = md_path.stem
            doc_id = stem.split("_", 1)[0] if "_" in stem else stem
            if doc_id not in candidates:
                meta = dict(catalog.get(doc_id) or {"doc_id": doc_id, "title": stem})
                candidates[doc_id] = (md_path, meta)
    return candidates


def materialize_stage_workspace(
    stage_root: Path,
    *,
    source_db_dir: Path,
    source_corpus_dir: Path,
    visible_doc_ids: tuple[str, ...] | list[str] | None = None,
    visible_corpus_config: dict[str, Any] | Path | None = None,
    background_corpus_dir: Path | None = None,
    goal_payload: dict[str, Any],
    gated_writes: bool,
    capabilities: dict[str, bool] | None = None,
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

    source_db_dir = Path(source_db_dir).resolve()
    src_store = TidasStore(source_db_dir)
    dst_store = TidasStore(db_dir)
    cow_sqlite = source_db_dir / "lci_store.sqlite"
    if cow_sqlite.is_file():
        dst_sqlite = db_dir / "lci_store.sqlite"
        wal = source_db_dir / "lci_store.sqlite-wal"
        if wal.is_file() and wal.stat().st_size:
            from contextlib import closing

            with closing(sqlite3.connect(f"{cow_sqlite.as_uri()}?mode=ro", uri=True)) as source, closing(
                sqlite3.connect(dst_sqlite)
            ) as target:
                source.backup(target)
        else:
            shutil.copyfile(cow_sqlite, dst_sqlite)
        os.chmod(dst_sqlite, 0o644)
        # Preserve native assets when a previous stage is inherited. The immutable base can stay indexed.
        for category in WRITABLE_CATEGORIES:
            source = source_db_dir / category
            if source.is_dir():
                shutil.copytree(source, db_dir / category)
    else:
        for key, rec in src_store.load_all().items():
            kind, ident, ver = parse_entity_key_str(key)
            cat = KIND_TO_CATEGORY[kind]
            atomic_write_json(db_dir / cat / f"{ident}_{ver}.json", strip_platform_fields(rec["payload"]))
        dst_store.rebuild_index()

    src_candidates = _collect_corpus_candidates(source_corpus_dir)
    resolved_cfg = resolve_visible_corpus_config(visible_corpus_config) if visible_corpus_config is not None else None

    mounted_sources: dict[str, tuple[Path, dict[str, Any]]] = {}
    excluded_ids: set[str] = set()
    stage_local_ids: tuple[str, ...] = ()
    corpus_mode = "whitelist" if visible_doc_ids is not None else "full_source_corpus"
    mount_bg = False

    if resolved_cfg is not None and resolved_cfg["corpus_mode"] == "temporally_scoped_open_pool":
        corpus_mode = "temporally_scoped_open_pool"
        mount_bg = bool(resolved_cfg["mount_clean_background_pool"])
        excluded_ids = set(resolved_cfg["excluded_future_or_leaked_doc_ids"])
        stage_local_ids = tuple(resolved_cfg["stage_local_corpus_doc_ids"])

        pool: dict[str, tuple[Path, dict[str, Any]]] = {}
        if mount_bg:
            bg_dir = (
                Path(background_corpus_dir).resolve()
                if background_corpus_dir is not None
                else (Path(__file__).resolve().parents[1] / "datasets" / "_shared_snapshots" / "open_corpus_pool")
            )
            if not bg_dir.is_dir():
                raise ValueError(
                    "temporally_scoped_open_pool requires a valid background_corpus_dir when "
                    f"mount_clean_background_pool=True; directory not found: {bg_dir}"
                )
            pool.update(_collect_corpus_candidates(bg_dir))
        pool.update(src_candidates)

        missing_local = [
            did for did in stage_local_ids if did not in excluded_ids and did not in pool
        ]
        if missing_local:
            raise FileNotFoundError(
                f"stage_local_corpus_doc_ids missing from visible corpus sources: {missing_local}"
            )
        for doc_id, item in sorted(pool.items()):
            if doc_id in excluded_ids:
                continue
            mounted_sources[doc_id] = item
    else:
        if resolved_cfg is not None:
            excluded_ids = set(resolved_cfg["excluded_future_or_leaked_doc_ids"])
            stage_local_ids = tuple(resolved_cfg["stage_local_corpus_doc_ids"])
            allowed_ids = set(stage_local_ids) if stage_local_ids else None
        else:
            allowed_ids = None if visible_doc_ids is None else set(visible_doc_ids)

        for doc_id, item in sorted(src_candidates.items()):
            if doc_id in excluded_ids:
                continue
            if allowed_ids is not None and doc_id not in allowed_ids:
                continue
            mounted_sources[doc_id] = item

    visible_docs_meta: list[dict[str, Any]] = []
    for doc_id, (md_path, meta) in sorted(mounted_sources.items()):
        shutil.copyfile(md_path, corpus_dir / "docs" / f"{doc_id}.md")
        meta_copy = dict(meta)
        meta_copy.setdefault("doc_id", doc_id)
        meta_copy.setdefault("title", doc_id)
        visible_docs_meta.append(meta_copy)

    # Hard check that excluded temporal docs never materialized into docs/
    leaked = [did for did in excluded_ids if (corpus_dir / "docs" / f"{did}.md").exists()]
    if leaked:
        raise AssertionError(f"Excluded temporal/leaked documents materialized in corpus: {leaked}")

    atomic_write_json(corpus_dir / "catalog.json", {"documents": visible_docs_meta})
    atomic_write_json(
        corpus_dir / "mount_manifest.json",
        {
            "schema": "lci-bench.corpus-mount-manifest.v1",
            "corpus_mode": corpus_mode,
            "mount_clean_background_pool": mount_bg,
            "mounted_doc_count": len(visible_docs_meta),
            "mounted_doc_ids": sorted(mounted_sources.keys()),
            "excluded_future_or_leaked_doc_ids": sorted(excluded_ids),
            "stage_local_corpus_doc_ids": list(stage_local_ids),
        },
    )
    CorpusStore(corpus_dir).rebuild_index()

    atomic_write_json(stage_root / "public_goal.json", goal_payload)
    mode_path = stage_root / ".bench_mode.json"
    mode_payload: dict[str, Any] = {"gated_writes": bool(gated_writes)}
    if capabilities:
        for cap_key, cap_val in capabilities.items():
            mode_payload[str(cap_key)] = bool(cap_val)
    atomic_write_json(mode_path, mode_payload)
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
    "resolve_visible_corpus_config",
]
