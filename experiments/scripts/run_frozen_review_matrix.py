#!/usr/bin/env python3
"""CLI entrypoint for the zero-build 2x2 frozen-candidate cross-family independent review study."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS_DIR = REPO_ROOT / "experiments"
if str(EXPERIMENTS_DIR) not in sys.path:
    sys.path.insert(0, str(EXPERIMENTS_DIR))

from lci_bench.frozen_review_study import run_frozen_review_matrix  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 2x2 frozen-candidate cross-family independent review study.")
    parser.add_argument("--manifest", required=True, help="JSON file with `candidates` and `reviewers` lists.")
    parser.add_argument("--out-dir", required=True, help="Output directory for OS-sandboxed review cells & summary JSON.")
    parser.add_argument("--allow-degraded-sandbox", action="store_true")
    parser.add_argument("--allow-astra", action="store_true")
    args = parser.parse_args(argv)

    spec = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    out = run_frozen_review_matrix(
        candidates=list(spec.get("candidates") or []),
        reviewers=list(spec.get("reviewers") or []),
        out_dir=Path(args.out_dir),
        allow_degraded_sandbox=bool(args.allow_degraded_sandbox),
        allow_astra=bool(args.allow_astra),
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
