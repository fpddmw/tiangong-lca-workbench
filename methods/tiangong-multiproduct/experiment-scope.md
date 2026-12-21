# Experiment Scope Override (M1 Workspace Rule)

This workspace is an isolated run of the `tiangong-multiproduct` production method.

1. **Task Brief Precedence**: The objectives, target product(s), functional unit, system boundary, evaluated indicators, reference period, and resource/scope limits declared in `task.md` and `inputs/` strictly **override** optional defaults in `docs/production-defaults.md`. In particular, never silently expand a single-product or cradle-to-gate task into an enterprise-wide or cradle-to-grave study.
2. **Isolated Project Container**: Keep all project artifacts inside `./projects/` by setting `TIANGONG_LCA_PROJECTS_DIR="$PWD/projects"` (in a subshell or command prefix) when invoking `bin/project.py`, `bin/trace.py`, or `bin/lca-release`. Never read from or write to any external production repository's `projects/`, `runs/`, or `workspace/`.
3. **Equal Safety, Auth, and Rights Boundaries**: Do not copy `.env`, credentials, or session tokens into this workspace; do not perform unauthorized remote writes or shared-flow creation; enforce source rights (`external_upload_allowed`) and honest reporting of gaps and limitations.
4. **Intentionally Excluded Host-Only Files**: `.env`, `.env.example`, `bin/env_run.py`, `bin/persist.py`, `docs/research-plan.md`, and `docs/native-smoke.md` are intentionally omitted from this isolated `work/` directory. Credentialed remote queries or authorized writes remain host/operator-mediated.
