"""Read the frozen sampling frame and enumerate atomically fingerprinted post-freeze source locators."""

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3

from audit_v2_sampling import ARCHIVE
from native_bench.offline_lca_cli import atomically
from run_v2_overnight_campaign import OUT, ROOT, VALIDITY, verify_freeze


def protected_source(path):
    try:
        rel = path.relative_to(ARCHIVE)
    except ValueError:
        return True
    forbidden = {".git", ".secrets", ".control", ".venv"}
    return (not rel.parts or any(p in forbidden or p.startswith(".env") for p in rel.parts)
            or path.resolve() != path)


def locators(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"path", "relative_path", "file"} and isinstance(item, str):
                yield item
            else:
                yield from locators(item)
    elif isinstance(value, list):
        for item in value:
            yield from locators(item)


def inventory():
    verify_freeze()
    sampled = json.loads((VALIDITY / "01_task_sampling_ledger.json").read_bytes())
    qualified = {r["scope_sha256"]: r["archetype"] for r in sampled["cases"] if not r["metadata_exclusions"]}
    found = []
    with sqlite3.connect((ARCHIVE / ".control/harness.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.execute("pragma query_only=ON")
        for task, scope, label, references in db.execute(
                "select task_id,scope_id,label,source_refs_json from work_scope_items order by task_id,scope_id"):
            hashed = hashlib.sha256(f"{task}/{scope}".encode()).hexdigest()
            if hashed not in qualified:
                continue
            paths = sorted(set(locators(json.loads(references or "[]"))))
            choices = []
            for raw in paths:
                path = Path(raw).expanduser()
                if not path.is_absolute():
                    path = ARCHIVE / path
                if protected_source(path) or not path.is_file():
                    continue
                choices.append({"archive_locator": str(path.relative_to(ARCHIVE)), "bytes": path.stat().st_size})
            found.append({"scope_key": hashed, "study": task, "label": label,
                          "archetype": qualified[hashed], "source_locators": choices})
    return sorted(found, key=lambda r: r["scope_key"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    path = OUT / "heldout_source_audit" / "internal_scope_candidates.private.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    entries = inventory()
    atomically(path, entries)
    print(sum(bool(r["source_locators"]) for r in entries), "scope locators backed by readable archive files.")


if __name__ == "__main__":
    main()
