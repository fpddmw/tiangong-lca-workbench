#!/usr/bin/env python3
"""Unified thin CLI entry for M1 multi-product workspace operations.

Single-process lookups, schema validation, and local 3-step solving belong
directly to the native `tiangong-lca` CLI (see `common-capabilities.md`).
`lca-work` covers only multi-run diagnostics, factual diffs, cross-product
observation, project whiteboard/shared facts, TIDAS admission gate, and
local release packaging.
"""
from __future__ import annotations

import sys

TOP_HELP = """\
usage: lca-work <command> [args...]

M1 workspace helper (zero overlap with native `tiangong-lca` CLI).
For single-process lookup, unit-chain inspection, `validate`, and local
3-step solving (`prepare -> calculate -> calculation result|compare`),
call `tiangong-lca` directly (see `common-capabilities.md`).

commands:
  project   <init|add|status|shared-fact ...>
            Manage project folder, open questions whiteboard, and shared facts.
  inspect   <RUN... | --methods | --background ... | --root P --plan PLAN ... | --hygiene DIR ...>
            Multi-run verification, canonical EF3.1 method names, advisory
            materiality, background comparison, and zero-leak hygiene scan.
  audit     <--root P --plan PLAN | --package DIR> [--facts-out FILE] [--markdown] [--strict]
            Objective M1 batch diagnostics: coverage/cutoffs/DQI counts, TIDAS UUID@version
            conflicts, identical/linear product vectors, opposite-sign scenario changes, and claim refs.
  compare   <runs|processes|cross|background> [args...]
            Factual run diffs (incl. 1:1 pass-through edges & root alignment),
            TIDAS process diffs (source-only / uncertainty-only swaps),
            cross-product shared-process/cutoff exposure, and 4-layer background checks.
  gate      <run_dir> [--strict] [--offline] [--flow-catalog ...] [--reference-documents ...] [--json]
            Deterministic TIDAS admission gate and CLI validate wrapper.
  release   <inventory|check|freeze|verify|export-pkg ...>
            Local immutable release verification and minimal delivery package export.
  persist   <run_dir> [args...]
            Authorized remote draft persistence ONLY (requires explicit user approval).

Use `lca-work <command> --help` for full options of any subcommand.
"""

COMPARE_HELP = """\
usage: lca-work compare <runs|processes|cross|background> [args...]

subcommands:
  runs       <base_dir> <other_dir> [--force-delta] [--markdown]
             Compare two native or flat calculation run directories.
  processes  <base_path> <other_path> [--base-anchors ...] [--other-anchors ...] [--markdown]
             Compare TIDAS process JSON file(s), separating source-only and uncertainty edits.
  cross      [runs... | --root P --plan PLAN] [--shared-facts ...] [--scale ...] [--markdown]
             Observe shared processes, direct/network flows, unlinked cutoff exposure, and supplier divergences.
  background [--process P.json] [--lci L.json] [--run DIR ...] [--target UUID[@VER]] [--flow UUID ...] [--markdown]
             Compare raw unit exchanges, published LCI, solved matrix column, and conditional sensitivity.
"""


def _dispatch_exit(rc) -> int:
    if isinstance(rc, int):
        return rc
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        sys.stdout.write(TOP_HELP)
        return 0

    cmd, rest = args[0], args[1:]
    orig_argv = sys.argv
    try:
        if cmd == "project":
            import project

            sys.argv = ["lca-work project", *rest]
            return _dispatch_exit(project.main(rest))

        if cmd == "inspect":
            import production_audit

            sys.argv = ["lca-work inspect", *rest]
            return _dispatch_exit(production_audit.main())

        if cmd == "audit":
            import foreground_audit

            return _dispatch_exit(foreground_audit.main(rest))

        if cmd == "compare":
            if not rest or rest[0] in ("-h", "--help", "help"):
                sys.stdout.write(COMPARE_HELP)
                return 0
            sub, sub_rest = rest[0], rest[1:]
            if sub in ("runs", "processes"):
                import diff_models

                sys.argv = ["lca-work compare", sub, *sub_rest]
                return _dispatch_exit(diff_models.main([sub, *sub_rest]))
            if sub == "cross":
                import cross_product

                sys.argv = ["lca-work compare cross", *sub_rest]
                return _dispatch_exit(cross_product.main(sub_rest))
            if sub == "background":
                import background_projection

                sys.argv = ["lca-work compare background", *sub_rest]
                return _dispatch_exit(background_projection.main(sub_rest))
            sys.stderr.write(f"lca-work compare: unknown subcommand {sub!r}\n\n{COMPARE_HELP}")
            return 2

        if cmd == "gate":
            import gate

            sys.argv = ["lca-work gate", *rest]
            return _dispatch_exit(gate.main(rest))

        if cmd == "release":
            import production_release

            sys.argv = ["lca-work release", *rest]
            return _dispatch_exit(production_release.main())

        if cmd == "persist":
            import persist

            sys.argv = ["lca-work persist", *rest]
            return _dispatch_exit(persist.main(rest))

        sys.stderr.write(f"lca-work: unknown command {cmd!r}\n\n{TOP_HELP}")
        return 2
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        sys.stderr.write(f"{exc.code}\n")
        return 1
    finally:
        sys.argv = orig_argv


if __name__ == "__main__":
    sys.exit(main())
