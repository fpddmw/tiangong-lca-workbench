"""Make a path-neutral intake copy of an external PCF export. Never modify the source."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

if __package__:
    from . import stage
else:
    import stage

from audit_hygiene import hygiene_scan  # noqa: E402
from prepare_run import require  # noqa: E402

SUMMARY = "export-summary.json"
EXTRA = {SUMMARY, "manifest.json", "history/session-manifest.json", "history/events.jsonl"}
OUTPUT = re.compile(rb'("outputDirectory"\s*:\s*)("(?:[^"\\]|\\.)*")')


def normalize_lcia(path, relative_dir):
    raw = path.read_bytes()
    doc = json.loads(raw)
    value = doc.get("outputDirectory")
    if not isinstance(value, str) or value == relative_dir or not ("/" in value or "\\" in value):
        return False
    # Keep exact numeric tokens, formatting, and all other engine bytes.
    edited, count = OUTPUT.subn(lambda m: m[1] + json.dumps(relative_dir).encode(), raw)
    require(count == 1 and json.loads(edited) == {**doc, "outputDirectory": relative_dir},
            "Ambiguous outputDirectory field")
    path.chmod(0o600)
    path.write_bytes(edited)
    return True


def make_copy(src, dest):
    require(src.is_dir() and not src.is_symlink(), "Expected original native intake export")
    require(not dest.exists() and not dest.is_symlink() and not stage.pr.is_within(dest, src),
            "Use a new destination outside the original package")
    stage.pr._check_outside_repo(dest, stage.ROOT)
    original = stage.inventory(src)
    require(SUMMARY in original and "manifest.json" in original, "Missing native summary or manifest")
    report = json.loads((src / SUMMARY).read_text())
    require(report.get("layout") == "intake" and report.get("schema_version") == 1, "Expected native intake layout")
    files = report["files"]
    require(set(original) - EXTRA == set(files), "Different files from native export inventory")
    for rel, entry in files.items():
        require(original[rel] == entry["exported_sha256"] and (src / rel).stat().st_size == entry["bytes"],
                "Native export hash or size changed")
    dest.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp) / "new"
        root.mkdir(mode=0o700)
        package = root / "package"
        # The upstream summary attests to the original bytes. Retain it only in the original.
        shutil.copytree(src, package, symlinks=True, copy_function=shutil.copyfile,
                        ignore=lambda folder, names: [SUMMARY] if Path(folder) == src else [])
        copied = {k: v for k, v in original.items() if k != SUMMARY}
        require(stage.inventory(package) == copied, "Input changed during copy")
        changed = {}
        for rel in sorted(files):
            if re.fullmatch(r"models/[^/]+/calc_lcia\.json", rel):
                if normalize_lcia(package / rel, Path(rel).parent.as_posix()):
                    changed[rel] = "outputDirectory"
        derived = stage.inventory(package)
        require({k for k in copied if copied[k] != derived[k]} == set(changed), "Unexpected file change")
        scan = hygiene_scan(package)
        require(scan["ok"], "Other hygiene issues: " + str(sorted({v["code"] for v in scan["violations"]})))
        require(stage.inventory(src) == original, "Original changed while preparing the copy")
        receipt = dict(schema="pcf-intake-copy/1", original=original, package=derived,
                       omitted=[SUMMARY], normalized=changed, hygiene=scan)
        stage.save(root / "receipt.json", receipt)
        require(not dest.exists() and not dest.is_symlink(), "Destination already exists")
        root.rename(dest)
    return receipt


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    receipt = make_copy(args.source, args.out)
    print(json.dumps(dict(changed_paths=len(receipt["normalized"]), hygiene=receipt["hygiene"]["ok"])))


if __name__ == "__main__":
    main()
