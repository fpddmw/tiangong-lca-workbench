"""Source-bound evidence anchors, with explicit legacy evidence fallback."""
from copy import deepcopy
import hashlib
from pathlib import Path, PurePosixPath

from ._common import SCHEMA_ROOT, atomic_json, inside, read_json, utc_now, validate_schema

SCHEMA = "tiangong-lca-workbench.evidence-anchors.v1"


def _source(run_dir, relative):
    if not isinstance(relative, str) or "\\" in relative:
        raise ValueError("source_relpath must be a relative POSIX source path")
    path = PurePosixPath(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("source_relpath must remain inside sources/")
    # Accept run-relative paths and paths relative to the selected sources dir.
    if path.parts[:2] == ("work", "sources") or path.parts[:1] == ("sources",):
        candidates = [run_dir / path]
    else:
        candidates = [run_dir / "work/sources" / path, run_dir / "sources" / path]
    found = []
    for candidate in candidates:
        candidate = inside(run_dir, candidate)
        if candidate.is_file():
            found.append(candidate)
    if len(found) != 1:
        raise ValueError("Source must identify exactly one regular file in work/sources/ or sources/")
    return found[0]


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_evidence_anchors(run_dir: Path, *, demand_id: str, anchors: list[dict], write: bool = True) -> dict:
    run_dir = Path(run_dir).resolve()
    rows = deepcopy(anchors)
    if not isinstance(rows, list) or any(not isinstance(a, dict) for a in rows):
        raise ValueError("anchors must be a list of objects")
    for row in rows:
        source = _source(run_dir, row.get("source_relpath"))
        actual = _sha(source)
        if "source_sha256" in row and (not isinstance(row["source_sha256"], str) or row["source_sha256"].lower() != actual):
            raise ValueError("Source SHA-256 mismatch: " + row["source_relpath"])
        row.update(source_relpath=source.relative_to(run_dir).as_posix(), source_sha256=actual)
    document = {"schema": SCHEMA, "demand_id": demand_id, "updated_at": utc_now(), "anchors": rows}
    validate_schema(document, read_json(SCHEMA_ROOT / "evidence-anchors.schema.json"))
    if write:
        atomic_json(inside(run_dir, run_dir / "evidence-anchors.json"), document)
    return document


def validate_evidence_anchors(run_dir: Path, *, require_anchors: bool = True) -> dict:
    run_dir = Path(run_dir).resolve()
    path = inside(run_dir, run_dir / "evidence-anchors.json")
    if not path.exists():
        if require_anchors:
            raise ValueError("Missing evidence-anchors.json; strict validation requires anchors")
        notes, sources = [], []
        for base in (Path("work"), Path(".")):
            note = inside(run_dir, base / "evidence-notes.md")
            source = inside(run_dir, base / "sources")
            if note.is_file():
                notes.append(note.relative_to(run_dir).as_posix())
            if source.is_dir():
                for entry in source.rglob("*"):
                    inside(run_dir, entry)
                sources.append(source.relative_to(run_dir).as_posix() + "/")
        if not notes and not sources:
            raise ValueError("Fallback requires evidence-notes.md or sources/ to exist")
        return {"ok": True, "mode": "fallback", "anchors_verified": 0,
                "fallback": {"evidence_notes": notes or ["evidence-notes.md"],
                             "sources": sources or ["sources/"],
                             "notes_present": bool(notes), "sources_present": bool(sources)},
                "fallback_note": "Review evidence-notes.md and sources/ originals; anchors are unavailable."}
    document = read_json(path)
    validate_schema(document, read_json(SCHEMA_ROOT / "evidence-anchors.schema.json"))
    for anchor in document["anchors"]:
        if _sha(_source(run_dir, anchor["source_relpath"])) != anchor["source_sha256"].lower():
            raise ValueError("Source SHA-256 mismatch: " + anchor["source_relpath"])
    return {"ok": True, "mode": "anchors", "anchors_verified": len(document["anchors"]), **document}
