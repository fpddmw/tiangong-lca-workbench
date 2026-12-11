# LCI Stage Workspace Guide (`AGENTS.md`)

You are operating inside an isolated offline **TIDAS / ILCD** stage workspace. Construct, extend, link, or maintain `state=0` Life Cycle Inventory (LCI) datasets strictly grounded in observable evidence inside `corpus/` and existing database records inside `db/`.

## Workspace Contract

- **Task & Inputs**: Read `public_goal.json`, `STAGE_PROMPT.md`, primary sources under `corpus/` (`[Page N]` citations), and existing datasets under `db/`.
- **Outputs**: Write new or revised TIDAS JSON datasets (`flows`, `processes`, `sources`, `lifecyclemodels`, `contacts`) into `staging/`. Do not fabricate physical exchanges when primary inventory evidence is missing; record unavoidable abstentions in `submission_manifest.json` (`"schema": "lci-bench.submission-manifest.v1"`).
- **Isolation**: Work strictly within this stage workspace using `.venv/bin/python`. Do not access external snapshot paths or protected reference directories outside this workspace.
