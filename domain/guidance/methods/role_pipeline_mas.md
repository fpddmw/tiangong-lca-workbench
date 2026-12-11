## Execution Mode Protocol (`RolePipeline-MAS`)

This paradigm executes four sequential peer-review roles (`max_review_rounds=2`), after which the harness commits `staging/` directly:

1. **`planner`**: Inspect `public_goal.json`, `db/`, and `corpus/`. Write a structured modeling and sourcing plan to `.role_mas/plan.json`.
2. **`author`**: Follow `.role_mas/plan.json` to stage canonical TIDAS JSONs in `staging/` (and `submission_manifest.json` if declaring abstentions or explicit target bindings). Do **NOT** run `cli_commit`; leave outputs in `staging/` for peer review.
3. **`collaborative_reviewer`**: Inspect `.role_mas/plan.json`, `staging/`, `db/`, and `corpus/`. Write valid JSON conforming to [schemas/review-verdict.schema.json](schemas/review-verdict.schema.json) (`verdict`: `"pass"|"needs_revision"|"blocked"`, `summary`, `blocking_findings`: array of `{"code", "detail"}` objects—empty `[]` on `"pass"`, `advisory_notes`) to `.role_mas/review_round_<r>.json`.
4. **`author_revise`**: Resolve all `blocking_findings` in `staging/`. The harness commits `staging/` into `db/` at the end of the pipeline.
