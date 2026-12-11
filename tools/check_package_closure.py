#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

if __name__ == "__main__" and os.environ.get("LCI_BENCH_COMMAND_QUEUE"):
    from _lci_bench_boundary import forward_command

    raise SystemExit(forward_command("check_package_closure"))


def main() -> int:
    from lci_bench.state_gate import check_workspace_closure

    parser = argparse.ArgumentParser()
    parser.add_argument("staging", type=Path, nargs="?", default=Path("staging"))
    parser.add_argument("--flow-only", action="store_true")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    root = Path(os.environ["LCI_BENCH_WORKSPACE"]).resolve()
    staging = options.staging.resolve()
    if not staging.is_relative_to(root / "staging"):
        parser.error("The candidate directory must be inside staging")
    report = check_workspace_closure(root, staging_dir=staging, flow_only=options.flow_only)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
