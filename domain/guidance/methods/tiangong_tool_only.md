## Mounted Capabilities & Commit (`TianGong-Tool-Only`)

- **Available Tools**: Full TianGong domain CLI and verification tooling are mounted without specialized Skills—see [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md):
  - `.venv/bin/tiangong-lca` (`@tiangong-lca/cli@0.4.5` schema/business/reference validation, flow search/get, contract inspection)
  - `.venv/bin/python tools/flow_tool.py` (4-layer Flow builder & guardrail checker)
  - `.venv/bin/python tools/check_package_closure.py staging --json` & `.venv/bin/python -m lci_bench.cli_db --stage-root . {search|get|trace-refs|check-closure}`
  - `.venv/bin/python tools/science_check.py {projection|impact-probe} staging --json`
  - `.venv/bin/python -m lci_bench.cli_corpus` / `tools/evidence_pages.py`
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
