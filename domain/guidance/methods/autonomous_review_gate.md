## Execution Mode Protocol (`Autonomous-Review-Gate`)

This paradigm pairs an autonomous author with a mandatory deterministic state/closure gate and an OS-Seatbelt read-only, CoT-stripped independent reviewer (`max_review_rounds=2`, SHA-256 hash-bound atomic commit).

### Author (`author` / `author_revise`)
- Stage canonical TIDAS JSONs in `staging/` (or an abstention-only `submission_manifest.json` with `"schema": "lci-bench.submission-manifest.v1"` when primary physical evidence is missing). Direct writes to `db/` are denied by the OS sandbox.
- Self-check before exiting: `.venv/bin/python tools/check_package_closure.py staging --json` and `.venv/bin/tiangong-lca dataset <type> validate --checks schema,business,references --json`.
- If a review round returns `blocking_findings`, inspect and resolve each cited scientific/metadata issue in `staging/`.

### Independent Reviewer (`independent_reviewer`, Read-Only Sandbox)
- You are isolated from `staging/` and `.cli_prompts/` and may inspect only the frozen `packet_path`, `corpus/`, `docs/`, and [schemas/review-verdict.schema.json](schemas/review-verdict.schema.json).
- Audit ONLY the frozen packet against primary `[Page N]` evidence and scientific/guardrail rules. Never block `pass` for minor missing secondary utilities or design-scenario notes allowed by `TG-DATA-DEFAULTS` P1–P3.
- Write ONLY valid JSON conforming to [schemas/review-verdict.schema.json](schemas/review-verdict.schema.json) to `verdict_file`:
  - `verdict`: `"pass"`, `"needs_revision"`, or `"blocked"`.
  - `blocking_findings`: array of `{"code": "<slug>", "detail": "<evidence-backed issue>"}` objects (must be `[]` when `verdict` is `"pass"`).
  - Include concise `summary` and optional `advisory_notes`.
