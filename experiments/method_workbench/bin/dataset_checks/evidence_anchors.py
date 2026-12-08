"""Source-bound evidence anchors, with explicit legacy evidence fallback."""
import argparse
import json
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from execution_lease import atomic_json
from ledger import now_utc
from workspace_files import scientific_path, sha256_file

SCHEMA = "tiangong-lca-workbench.evidence-anchors.v1"
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas/evidence-anchors.schema.json"


def _anchors_path(run_dir):
    path = run_dir / "evidence-anchors.json"
    if path.is_symlink():
        raise ValueError("evidence-anchors.json must be a regular file without aliases")
    return path


def _validate(document):
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    try:
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(document)
    except ValidationError as exc:
        raise ValueError(f"Invalid evidence anchor at {exc.json_path}: {exc.message}") from exc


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
        resolved = scientific_path(run_dir, candidate, must_exist=False)
        if resolved != candidate:
            raise ValueError("Source paths must identify originals within sources/ without aliases")
        if resolved.is_file():
            found.append(resolved)
    if len(found) != 1:
        raise ValueError("Source must identify exactly one regular file in work/sources/ or sources/")
    return found[0]


def build_evidence_anchors(run_dir: Path, *, demand_id: str, anchors: list[dict], write: bool = True) -> dict:
    run_dir = Path(run_dir).resolve()
    if not isinstance(anchors, list) or any(not isinstance(a, dict) for a in anchors):
        raise ValueError("anchors must be a list of objects")
    rows = []
    for row in anchors:
        source = _source(run_dir, row.get("source_relpath"))
        actual = sha256_file(source)
        if "source_sha256" in row and (not isinstance(row["source_sha256"], str) or row["source_sha256"].lower() != actual):
            raise ValueError("Source SHA-256 mismatch: " + row["source_relpath"])
        rows.append({**row, "source_relpath": source.relative_to(run_dir).as_posix(), "source_sha256": actual})
    document = {"schema": SCHEMA, "demand_id": demand_id, "updated_at": now_utc(), "anchors": rows}
    _validate(document)
    if write:
        atomic_json(_anchors_path(run_dir), document)
    return document


def validate_evidence_anchors(run_dir: Path, *, require_anchors: bool = True) -> dict:
    run_dir = Path(run_dir).resolve()
    path = _anchors_path(run_dir)
    if not path.exists():
        if require_anchors:
            raise ValueError("Missing evidence-anchors.json; strict validation requires anchors")
        notes, sources = [], []
        for base in (Path("work"), Path(".")):
            note = scientific_path(run_dir, base / "evidence-notes.md", must_exist=False)
            source = scientific_path(run_dir, base / "sources", must_exist=False)
            if note.is_file():
                notes.append(note.relative_to(run_dir).as_posix())
            if source.is_dir():
                for entry in source.rglob("*"):
                    scientific_path(run_dir, entry, must_exist=False)
                sources.append(source.relative_to(run_dir).as_posix() + "/")
        if not notes and not sources:
            raise ValueError("Fallback requires evidence-notes.md or sources/ to exist")
        return {"ok": True, "mode": "fallback", "anchors_verified": 0,
                "fallback": {"evidence_notes": notes, "sources": sources,
                             "notes_present": bool(notes), "sources_present": bool(sources)},
                "fallback_note": "Review evidence-notes.md and sources/ originals; anchors are unavailable."}
    document = json.loads(path.read_text(encoding="utf-8"))
    _validate(document)
    for anchor in document["anchors"]:
        if sha256_file(_source(run_dir, anchor["source_relpath"])) != anchor["source_sha256"].lower():
            raise ValueError("Source SHA-256 mismatch: " + anchor["source_relpath"])
    return {"ok": True, "mode": "anchors", "anchors_verified": len(document["anchors"]), **document}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--allow-legacy", action="store_true")
    parser.add_argument("--build", type=Path, help="JSON document with demand_id and anchors to bind")
    args = parser.parse_args(argv)
    try:
        if args.build:
            spec = json.loads(args.build.read_text(encoding="utf-8"))
            result = build_evidence_anchors(args.run_dir, demand_id=spec["demand_id"], anchors=spec["anchors"])
        else:
            result = validate_evidence_anchors(args.run_dir, require_anchors=not args.allow_legacy)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
