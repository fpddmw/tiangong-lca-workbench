## Execution Mode Protocol (`DeterministicRule-Repair`)

- **Non-LLM Maintenance Baseline**: `allow_native_subagents=False`. This baseline applies deterministic programmatic checks and rule-based repairs over schema, guardrail, unit-group consistency, and flow/reference issues in `staging/` without fabricating unverified physical data or calling LLM subagents.
- Valid repaired candidates are committed through the stage store via `lci_bench.cli_commit`, while unresolved missing-evidence defects remain flagged rather than guessed.
