# Cross-Method Independent Production Guide (`methods/`)

This directory defines declarative manifests for running independent LCA production methods on the same business task and public materials inside the existing production repository (`tiangong-lca-workbench-icml`).

- **No generic benchmark harness, scheduler, or new CLI**: each method runs inside its own isolated directory (`<out>/work/`) via a fresh top-level native Codex or Antigravity session.
- **Evaluation repo stays untouched**: delivery packages use the existing `lca-delivery-pkg/1` format (`bin/lca-release export-pkg --branch experiment`) with explicit method identity omitted from evaluation-facing files. Method identity and run metadata remain strictly in operator/research-side `record/`.

---

## 1. Capability Boundary & Exhaustive 25-Skill Audit

Judgement criterion: **capabilities that read, parse, express, validate, calculate, or transport existing information can be shared; capabilities that prescribe evidence selection, modeling strategy, allocation/cut-off rules, remediation order, or pre-structured multi-product workflows belong to a Method.** Locked upstream skills (`.agents/skills/`, verified against `skills-lock.json`) are never edited or rewritten.

Upstream lock sources verified in `skills-lock.json` (`data-workspace.skills-lock.v1`, 22 skills + 15 support files = 253 locked files):
- `tiangong-ai/agent-skills` @ `bb83ba5b6a43f195e8be0bef502ecd996b07558b` (5 skills)
- `tiangong-lca/agent-skills` @ `a05374601996eba738e6c69b3128920b3f03a82c` (17 skills + `.agents/skills/scripts/`)
- Local repository production skills under `skills/` (3 skills)

### 1.1 Upstream Locked Skills (22 Skills + Shared Scripts)

| # | Skill / Asset | Path | Origin | Purpose | Bundled Scripts / Resources / Dependencies | M0 Visible | M1 Visible | Shared Underlying Capability | Classification & Rationale |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `academic-paper-download` | `.agents/skills/academic-paper-download` | `tiangong-ai/agent-skills` | Fetch & verify legal OA paper PDFs by DOI/title | `scripts/fetch.py`, `scripts/paper_fetch/*`, `references/*` (46 files; self-contained) | **Yes** | **Yes** | OA academic PDF retrieval (Unpaywall/S2/arXiv/browser handoff) | **Public info tool (pure operational)**. Zero LCA modeling prescriptions. |
| 2 | `document-granular-decompose` | `.agents/skills/document-granular-decompose` | `tiangong-ai/agent-skills` | Upload local PDF/Office/image to MinerU `/mineru_with_images` (`return_txt=true`) | `scripts/mineru_fulltext_extract.py`, `references/*` (7 files; needs `UNSTRUCTURED_*` env) | **Yes** (API gated by host env) | **Yes** | MinerU fulltext extraction API (subject to `external_upload_allowed`) | **Public parsing tool (pure operational)**. Copied into both workspaces; live API access is gated symmetrically by host `UNSTRUCTURED_*` env vars (if unavailable to either arm, narrow jointly and record in `information_access`). |
| 3 | `figshare-data-download` | `.agents/skills/figshare-data-download` | `tiangong-ai/agent-skills` | Browser-only download of Figshare files behind anti-bot checks | `scripts/figshare_data_download.py` (3 files; self-contained) | **Yes** | **Yes** | Public Figshare dataset download | **Public info tool (pure operational)**. Zero LCA modeling prescriptions. |
| 4 | `google-patents-fetch` | `.agents/skills/google-patents-fetch` | `tiangong-ai/agent-skills` | Search/fetch details/download PDFs from Google Patents | `references/tiangong-data-requirement.json` (3 files; calls `tiangong-ai data google-patents.patents`) | **Yes** | **Yes** | `tiangong-ai` Google Patents CLI | **Public info tool (pure operational)**. Zero LCA modeling prescriptions. |
| 5 | `web-resource-acquire` | `.agents/skills/web-resource-acquire` | `tiangong-ai/agent-skills` | Progressive HTTP → headless Chromium CDP → headed browser file acquisition | `scripts/acquire.ts`, `scripts/lib/*`, `references/headed-handoff.md` (21 files; Node 24 TS; cross-mentions #1 & #3) | **Yes** | **Yes** | Progressive web/PDF/XLSX acquisition | **Public info tool (pure operational)**. Zero LCA modeling prescriptions; only cross-mentions skills already shared with M0. |
| 6 | `lca-sci-search` | `.agents/skills/lca-sci-search` | `tiangong-lca/agent-skills` | SCI-only Tiangong KB search with LCA query formulation & SI cue detection | `scripts/run-lca-sci-search.ts`, `scripts/lib/*` (8 files; wraps `@tiangong-ai/cli`) | **No** | **Yes** | Installed `tiangong-ai` KB search CLI (same credentials if enabled) | **Mixed (search CLI + LCA query/SI heuristics)**. Underlying `tiangong-ai` SCI channel is shared by operator info-access config; LCA query wrapper stays in M1. |
| 7 | `tidas-contract-context` | `.agents/skills/tidas-contract-context` | `tiangong-lca/agent-skills` | Retrieve TIDAS schema/methodology/ruleset contracts from installed CLI | `SKILL.md`, `agents/openai.yaml` (2 files) | **No** | **Yes** | `tiangong-lca dataset <type> contract --include schema,methodology,ruleset` | **Thin CLI pointer**. Underlying CLI contract command is documented neutrally in `docs/common-capabilities.md` for both arms; skill packaging stays with M1. |
| 8 | `flow-hybrid-search` | `.agents/skills/flow-hybrid-search` | `tiangong-lca/agent-skills` | Search & compare TianGong Flow datasets | `scripts/run-flow-hybrid-search.mjs`, `scripts/lib/*`, `references/prompts.md` (12 files) | **No** | **Yes** | `tiangong-lca dataset flow search/get/list/versions` | **Mixed (search CLI + candidate screening guidance)**. Underlying `dataset flow search/get` is shared in `common-capabilities.md`; candidate-selection prompt guidance stays in M1. *(Note: M0 and M1 share identical CLI search endpoints, not identical screening prompts.)* |
| 9 | `process-hybrid-search` | `.agents/skills/process-hybrid-search` | `tiangong-lca/agent-skills` | Search & compare TianGong Process datasets | `scripts/run-process-hybrid-search.mjs`, `scripts/lib/*`, `references/prompts.md` (12 files) | **No** | **Yes** | `tiangong-lca dataset process search/get/list/versions` | **Mixed (search CLI + candidate screening guidance)**. Same split as #8. |
| 10 | `lifecyclemodel-hybrid-search` | `.agents/skills/lifecyclemodel-hybrid-search` | `tiangong-lca/agent-skills` | Search & compare TianGong Model datasets | `scripts/run-lifecyclemodel-hybrid-search.mjs`, `scripts/lib/*`, `references/prompts.md` (12 files) | **No** | **Yes** | `tiangong-lca dataset model search/get/list/versions` | **Mixed (search CLI + candidate screening guidance)**. Same split as #8. |
| 11 | `process-scope-statistics` | `.agents/skills/process-scope-statistics` | `tiangong-lca/agent-skills` | Bounded process scope statistics & reporting rules | `scripts/run-process-scope-statistics.mjs`, `scripts/lib/*`, `references/metric-definitions.md` (9 files) | **No** | **Yes** | `tiangong-lca dataset process statistics` | **Mixed (stats CLI + governance interpretation rules)**. Underlying CLI action available via `tiangong-lca`; skill stays in M1. |
| 12 | `tiangong-lca-remote-ops` | `.agents/skills/tiangong-lca-remote-ops` | `tiangong-lca/agent-skills` | Scoped remote reads & authorized atomic draft write routing | `scripts/update-process-references.mjs`, `scripts/verify-process-rows.mjs`, `references/process-write-routing.md` (10 files) | **No** | **Yes** | Read-only `tiangong-lca dataset <type> get/list/versions/list-references/validate/diff` | **Mixed (CLI reads + draft write routing strategy)**. Read-only CLI shared; write-routing skill stays in M1. |
| 13 | `tidas-data-import` | `.agents/skills/tidas-data-import` | `tiangong-lca/agent-skills` | Decide structured LCA import vs evidence authoring path | `SKILL.md`, `agents/openai.yaml` (2 files) | **No** | **Yes** | `tiangong-lca dataset import-lca convert`, `contract`, `validate` | **Domain workflow guidance**. Intake routing policy stays in M1. |
| 14 | `tidas-bilingual-transcreation` | `.agents/skills/tidas-bilingual-transcreation` | `tiangong-lca/agent-skills` | Evidence-supported bilingual field translation rules & CLI extract/apply | `SKILL.md`, `agents/openai.yaml` (2 files) | **No** | **Yes** | `tiangong-lca dataset <type> translations extract/apply` | **Domain rule skill**. Translation conventions stay in M1. |
| 15 | `process-automated-builder` | `.agents/skills/process-automated-builder` | `tiangong-lca/agent-skills` | Author canonical Process datasets with ILCD guardrails & Foundry boundaries | `scripts/run-process-automated-builder.mjs`, `references/ilcd_method_guardrails.md`, `operations-playbook.md`, `workflow-map.md` (11 files) | **No** | **Yes** | `tiangong-lca dataset process contract/validate` | **Domain Method**. Prescribes process authoring rules & ILCD guardrails. |
| 16 | `lifecyclemodel-automated-builder` | `.agents/skills/lifecyclemodel-automated-builder` | `tiangong-lca/agent-skills` | Author Lifecycle Model graphs from selected Processes | `scripts/run-lifecyclemodel-automated-builder.mjs`, `references/{model-contract,source-analysis,workflow}.md` (11 files) | **No** | **Yes** | `tiangong-lca dataset model contract/validate/prepare/calculate` | **Domain Method**. Prescribes model graph authoring & provider linkage workflow. |
| 17 | `lifecyclemodel-resulting-process-builder` | `.agents/skills/lifecyclemodel-resulting-process-builder` | `tiangong-lca/agent-skills` | Build & recover Model resulting-process groups | `scripts/run-lifecyclemodel-resulting-process-builder.mjs`, `assets/example-*`, `references/*` (15 files) | **No** | **Yes** | `tiangong-lca dataset model build-resulting-process/result-group` | **Domain Method**. Projection & result-group maintenance method. |
| 18 | `source-evidence-dataset-development` | `.agents/skills/source-evidence-dataset-development` | `tiangong-lca/agent-skills` | Top-level evidence-to-TIDAS dataset authoring orchestrator | `SKILL.md`, `agents/openai.yaml` (2 files; references #15 & #19) | **No** | **Yes** | Installed `tiangong-lca` CLI | **Domain Method**. Top-level authoring methodology. |
| 19 | `flow-governance-review` | `.agents/skills/flow-governance-review` | `tiangong-lca/agent-skills` | Flow identity governance & repair proposals using public rules | `scripts/read-public-rule.mjs`, `assets/tidas-public-rules/*`, `references/{decision-schema,tidas_flows.yaml,workflow}.md` (19 files) | **No** | **Yes** | `tiangong-lca dataset flow get/validate/diff` | **Domain Method**. Encodes flow governance decision schema & rules. |
| 20 | `lifecycleinventory-review` | `.agents/skills/lifecycleinventory-review` | `tiangong-lca/agent-skills` | Scientific review of Process/Flow/Model against public rules | `scripts/run-review.mjs`, `profiles/process/references/process-review-rules.md`, `assets/tidas-public-rules/*` (14 files) | **No** | **Yes** | `tiangong-lca dataset <type> validate` | **Domain Method**. Contains domain scientific review checklist. |
| 21 | `process-dedup-review` | `.agents/skills/process-dedup-review` | `tiangong-lca/agent-skills` | Compare Process candidates for scientific duplication | `scripts/run-process-dedup-review.mjs`, `references/review-rules.md` (9 files) | **No** | **Yes** | `tiangong-lca dataset process diff` | **Domain Method**. Encodes duplication judgement rules. |
| 22 | `current-account-dataset-review` | `.agents/skills/current-account-dataset-review` | `tiangong-lca/agent-skills` | Inspect & repair current-account owned drafts | `scripts/run-current-account-dataset-review.mjs`, `scripts/lib/*` (8 files) | **No** | **Yes** | `tiangong-lca dataset <type> list/get/validate` | **Domain Method**. Account-draft governance workflow. |
| S | Support scripts | `.agents/skills/scripts/` | `tiangong-lca/agent-skills` | Locked CLI launcher & skill validation helper scripts | 15 files (`run-cli.mjs`, `lib/cli-*.mjs`, `validate-skills.mjs`, etc.) | **No** | **Yes** | Direct `tiangong-lca` CLI in `PATH` | **M1 Skill Support**. Preserved intact in M1 so `skills-lock.json` verification passes unchanged inside M1 `work/`. |

### 1.2 Local Repository Skills (3 Skills)

| # | Skill | Path | Purpose | Internal Dependencies | M0 Visible | M1 Visible | Shared Underlying Capability | Classification & Rationale |
|---|---|---|---|---|---|---|---|---|
| L1 | `lca-production` | `skills/lca-production/SKILL.md` | Enterprise multi-product LCA production workflow (shared facts, product breakdown, round-2 remediation) | `AGENTS.md`, `docs/production-defaults.md`, `docs/production-checks.md`, `skills/lca-production-review`, `skills/lca-production-release`, `bin/project.py` | **No** | **Yes** | Public `tiangong-lca` CLI & local engine | **M1 Core Method**. Prescribes enterprise multi-product architecture, `shared-facts.json`, and remediation strategy. |
| L2 | `lca-production-review` | `skills/lca-production-review/SKILL.md` | Production-phase scientific self-check, materiality & hygiene remediation | `docs/production-checks.md`, `docs/production-defaults.md`, `bin/gate.py`, `bin/lca-check` | **No** | **Yes** | Local solver & `calculation result` | **M1 Core Method**. Encodes M1 self-check heuristics, `--materiality`, and two-round remediation gates. |
| L3 | `lca-production-release` | `skills/lca-production-release/SKILL.md` | Multi-round version organization, release freeze, and package handoff guidance | `docs/production-checks.md`, `docs/production-defaults.md`, `docs/trajectory.md`, `bin/lca-release` | **No** | **Yes** | **Operator-shared** technical tools (`bin/project.py`, `bin/trace.py`, `bin/lca-release`, `bin/lca-check --hygiene`) | **M1 Delivery Skill**. Technical freeze/export scripts are run by the **operator** in the production repo for both M0 and M1; M0 only reads neutral deliverable layout expectations in `docs/common-capabilities.md`. |

### 1.3 Round-1 Information Access & Credential Symmetry

- **Separate env profiles**: `bin/env_run.py` defines distinct `research` (SCI/AI/MinerU keys) and `readonly` (TianGong LCA OAuth read-only session) profiles; `research` is **not** a superset of `readonly`. Never copy `.env`, session files, private keys, or full environment dumps into `<out>/work/`.
- **Symmetry rule**: If both M0 and M1 have access to `tiangong-ai` SCI search and/or MinerU parsing (`document-granular-decompose`), both receive the same host capability and budget; if either is unavailable, narrow both or explicitly record the difference in `record/run.json["information_access"]`.
- **No global database snapshot**: Public web and online TianGong queries are live. Record access timestamps, exact dataset UUIDs/versions, and permitted summaries; explicitly note that global database version invariance across time is not guaranteed.
- **Comparable vs. differing surfaces**: M0 and M1 share identical installed `tiangong-lca` (`dataset search/get/list/versions/contract/validate/prepare/calculate`) and `tiangong-ai` CLIs plus the 5 pure operational `tiangong-ai/agent-skills` tools. M1 additionally loads the 17 `tiangong-lca/agent-skills` skills (including hybrid-search prompt guidance and `lca-sci-search` wrapper), 3 local production skills, `AGENTS.md`/`docs/production-defaults.md`/`docs/data-rules.md`, `.control/` guardrails, and local `bin/` production helpers. First-round results compare **M0 vs. M1 as complete packages** and cannot be attributed to a single skill.

---

## 2. Method Maintenance Rules

1. **Single source of truth, no duplicate skills in Git**: `methods/<id>/method.json` declares `id`, `version`, `project_root_mode`, and relative `copy_files` paths pointing to existing repository files. Never duplicate `.agents/skills/` or `skills/` inside `methods/`.
2. **Content-addressed method version**: `bin/prepare_method.py` records both the declared `method.version` and the actual `manifest_sha256` + `content_sha256` computed from every file delivered into `<out>/work/`. Two runs with the same version string but modified file bytes are always distinguishable.
3. **Locked upstream immutability**: Never edit `.agents/skills/`, `.control/reference-indexes/`, or `skills-lock.json`. Always keep `make check` passing (`253` locked skill files).
4. **Agent self-built assets stay per-run**: Scripts, mapping tables, templates, or local libraries authored by an Agent during a run belong exclusively to that run's workspace and `trajectory/` archive. They are **never** auto-promoted into `docs/common-capabilities.md` or another Method.
5. **Contamination check & override precedence**:
   - Before launching M0, inspect `record/run.json["visibility_check"]` for any global Codex/AGY skills or ancestor `AGENTS.md` files that could leak M1 instructions. If M0 actually loads M1 assets, mark the run contaminated and launch a fresh clean run.
   - For M1, `task.md` + `inputs/` always override `docs/production-defaults.md` optional defaults (enforced by `work/EXPERIMENT-SCOPE.md`), so a single-product cradle-to-gate task does not silently expand into an enterprise-wide cradle-to-grave study.

---

## 3. End-to-End Operator & Agent Workflow Commands

All operator commands run from the production repository root; `$ROOT` must be a **new directory outside the production repository tree**. Never mutate global `.env` to change `TIANGONG_LCA_PROJECTS_DIR` — always scope it inside a subshell `( export TIANGONG_LCA_PROJECTS_DIR=...; ... )`.

### 3.1 Prepare Workspaces (Operator — Once per Run)

```sh
# 1. Prepare M0 and M1 from the exact same task.md and public materials directory
python3 bin/prepare_method.py --method generic-native \
  --run-id R017 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R017"

python3 bin/prepare_method.py --method tiangong-multiproduct \
  --run-id R042 --task "$INPUT/task.md" --materials "$INPUT/public" --out "$ROOT/R042"
```

Verify `record/run.json` in both runs: identical `task.sha256` and `materials`, clean `visibility_check`, and distinct `projects_dir`:
- M0 (`R017`): `RUN_PROJECTS="$ROOT/R017/record/projects"` (operator-managed project container; M0 `work/` has no M1 project template).
- M1 (`R042`): `RUN_PROJECTS="$ROOT/R042/work/projects"` (native M1 project directory inside `work/`).

Initialize each run's isolated project container and stable `assets` archive task (**Operator**):

```sh
(
  set -eu
  export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  # Verify resolved project root before writing
  python3 -c 'import sys; sys.path.insert(0, "bin"); import project; print(project.projects_base())'
  python3 bin/project.py init sample "$(head -n 1 "$INPUT/task.md")"
  python3 bin/project.py add sample a "首件产品 A 交付与计算工作项" --delivery candidate
  python3 bin/project.py add sample assets "研究侧自建资产留存（仅历史归档，不作为成果交付）" --delivery report
)
```

### 3.2 Launch First Round `t0` (Production Agent — Fresh Top-Level Native Session)

Open `$ROOT/R017/work` in one fresh top-level Codex/AGY session (M0), and `$ROOT/R042/work` in a separate fresh top-level session (M1), using identical model, reasoning settings, budget, and information access. Send the **exact same initial business prompt** to both:

> 请按 `task.md` 和 `inputs/` 中的本轮材料完成委托，成果保存在本工作区，保留依据、可复算文件和未解决的问题。

### 3.3 Checkpoint `t0`: Collect Self-Built Assets & Capture Native Trace (Operator)

```sh
# Collect non-default created/modified assets from work/ into runs/assets/work/
python3 bin/prepare_method.py collect-assets --run-dir "$ROOT/R017" --project sample

# Optional for M0: mechanically stage explicitly selected deliverables into record/projects/sample/runs/a/work/
python3 bin/prepare_method.py stage-files --run-dir "$ROOT/R017" --project sample --task a \
  --map "outputs/model_a/prepared.json:model_a/prepared.json" \
  --map "outputs/model_a/result.json:model_a/result.json" \
  --map "outputs/model_a/lcia_25.json:model_a/lcia_25.json"

# Capture checkpoint t0 (use --host codex or --host agy; or --stream / --link for exported/pointer sessions)
(
  set -eu
  export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 bin/trace.py capture sample t0 --host agy --thread "$MAIN_ID" --task a --task assets
  python3 bin/trace.py verify sample
)
```

### 3.4 Round `t1` (Add Product B) and Round `t2` (Defect Revision)

1. **Deliver incremental materials without altering old inputs (Operator)**:

```sh
python3 bin/prepare_method.py add-input --run-dir "$ROOT/R017" --round t1 --materials "$INPUT/t1_product_b" --note "新增同企业产品 B 材料"
# Register task b in the run's isolated project root
( export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"; python3 bin/project.py add sample b "追加同企业产品 B 交付" --delivery candidate )
```

2. **Resume or hand off inside the same `work/` directory (Production Agent)**: record `SINCE` (UTC ISO timestamp) before resuming the original session or starting a clean handoff session in the same `work/`. Send identical follow-up business instructions to both arms.
3. **Collect updated assets & capture linked checkpoint (Operator)**:

```sh
python3 bin/prepare_method.py collect-assets --run-dir "$ROOT/R017" --project sample
(
  set -eu
  export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 bin/trace.py capture sample t1 --host agy --thread "$MAIN_ID" --since "$SINCE" \
    --related-to t0 --task a --task b --task assets
  python3 bin/trace.py verify sample
)
```

4. **Repeat for `t2` revision** (`add-input --round t2` → Agent revises in place → `collect-assets` → `trace.py capture sample t2 --related-to t1 --task a --task b --task assets`).

### 3.5 Inspect Historical Asset Versions & Derive Optional `assets.csv` (Operator)

```sh
(
  set -eu
  export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  python3 bin/trace.py verify sample
  python3 bin/trace.py show sample t0 runs/assets/work/scripts/split.py
  python3 bin/trace.py show sample t2 runs/assets/work/scripts/split.py
)

# Optional throwaway CSV index derived solely from trajectory manifests, events, and execution receipts
python3 bin/prepare_method.py assets-index --run-dir "$ROOT/R017" --project sample \
  --out "$ROOT/R017/record/assets.csv"
```

### 3.6 Neutral Freeze, Verify, Export Delivery Package & Record Research Mapping (Operator)

For evaluation-facing initial review packages:
- Set `plan.tasks.assets.role = "history"` so self-built scripts stay locked in research history and are **not** copied into `evidence/`.
- Set `plan.timeline = []` and `plan.timeline_limitation = "历史单独留存，未供本次成果初评使用"` so raw/sanitized conversation history is kept separate for research trajectory analysis.
- Pass `--branch experiment` so the default `workbench-icml` label does not leak M1 identity.
- Never include method IDs (`generic-native` / `tiangong-multiproduct`), research markers, `self_eval/`, or `external_upload_allowed=false` files in active delivery tasks.

```sh
(
  set -eu
  export TIANGONG_LCA_PROJECTS_DIR="$RUN_PROJECTS"
  bin/lca-release inventory sample
  bin/lca-release check sample "$PLAN"
  RELEASE_SHA=$(bin/lca-release freeze sample v1 "$PLAN" --owner "$OWNER" | python3 -c 'import json,sys; print(json.load(sys.stdin))')
  bin/lca-release verify sample v1 "$RELEASE_SHA"
  bin/lca-release export-pkg sample v1 --out "$ROOT/R017/delivery/v1" --branch experiment
  # Verify package hygiene, restricted-source exclusion, and forbidden markers; write operator-only mapping receipt
  python3 bin/prepare_method.py verify-pkg --run-dir "$ROOT/R017" \
    --pkg "$ROOT/R017/delivery/v1" --version v1 --release-sha "$RELEASE_SHA" \
    --registry "$RUN_PROJECTS/sample/enterprise/evidence-registry.json" \
    --screening-note "Neutral initial-review package; assets kept as history; timeline=[]"
)
```

---

## 4. External Method Integration Boundary: `Biaoo/b3ae-pcf-harness`

> **Verification basis**: Inspected read-only via authenticated GitHub API at pinned commit **`0a977bf50d06a2faf6dacc83a856af7fe97ceade`** (`2026-12-21T07:08:24Z`, branch `main`). No Biao source code was modified, copied into this repository, or executed in this round.

### 4.1 Verified Architecture, Inputs, Dependencies & Outputs

| Dimension | Verified Reality in `Biaoo/b3ae-pcf-harness@0a977bf5` |
|---|---|
| **Entrypoint & Modes** | `b3ae-run` routes 4 mutually exclusive modes: `enterprise_onboarding`, `product_modeling`, `blind_judge`, `coach_distill`. For cross-method production experiments, **only `enterprise_onboarding` + `product_modeling`** are in scope (`blind_judge` and `coach_distill` MUST remain disabled to preserve our production/evaluation separation). |
| **Native Deterministic Scripts** | `scripts/doctor.py --strict`, `scripts/validate_workspace.py --mode strict`, `scripts/derive_params.py`, `scripts/build_and_run.py --product <dir>`, `scripts/qa_gate.py --product <dir>`, `scripts/apply_patch.py` (reverse-patch enterprise shared facts with sibling `needs_recheck`). Optional `scripts/session_processor.py` creates anonymous digests (not needed when exporting into our evaluation repo). |
| **Inputs** | Enterprise layer: `workspace/<ent>/enterprise-context.yaml`, `catalog.csv`. Product layer: `products/<sku>/params.yaml` (declarative `process_graph` or registered `adapter`, `parameters`, `proxy_bindings`, `scenario_overrides`, bound to `enterprise_context_revision` + `enterprise_context_hash`) and `evidence/evidence-index.yaml` (dual timestamps `published_date`/`acquired_date` + 7-boolean rights matrix incl. `external_upload_allowed`). Controls: `eval/blind-manifest.yaml`, `registry/retrieval-protocols/RP-v0.1.yaml`. |
| **Runtime & Skill Dependencies** | Python >= 3.12 (`pyproject.toml`), Node 24, `@tiangong-lca/cli` `0.4.6` + local Model engine + LCIA factor cache (`allowRemoteLookup: false`), optional `@tiangong-lca/pcr` `0.4.16` snapshot reader. Ships 7 project skills (`.agents/skills/b3ae-*`) and declares 16 external skills (`skills-manifest.yaml`, pinned at `tiangong-ai/agent-skills@72ed3826`), including `tiangong-kb-{esg,report,sci,patent,textbook}-search`, `web-resource-acquire`, `academic-paper-download`, `google-patents-fetch`, `figshare-data-download`, plus `scripts/web_search.py` (`BRAVE_API_KEY`). Uses local proxy libraries `proxies/tiangong-verified/` and `proxies/literature-processes/`. |
| **Actual Output Hierarchy** | Per product: `result-card.json` / `result-card.md` (`{x_hat, U, Q, G}`), `qa-report.json`, optional `patch-proposal.yaml`, `runs/events.jsonl` (`schemas/event-trace.schema.json`), and per-run scenario folders `runs/run-<id>/<scenario>/` containing: `native/{input.json, prepared.json, result.json, summary.json}`, `{lci,lcia,activities,contributions,outcome,receipts,request,scenario,model}.json`, and per-node TIDAS JSON files. |
| **Supported Task Scope** | Primarily **single-product carbon footprint (PCF / GWP, ISO 14067 / PCR)** with enterprise onboarding + reverse-patch sharing across sibling SKUs (verified on `anta/152631104-tshirt` and `nike/IB1873-008`). Draft stage explicitly skips publishing-level TIDAS catalog metadata validation (`dataset model validate`). |

### 4.2 Field Mapping to `lca-delivery-pkg/1` (Format Transport Only)

| Biao Artifact / Field | Target in Neutral Delivery Project / `lca-delivery-pkg/1` | Mapping Notes |
|---|---|---|
| `runs/run-<id>/<scenario>/native/prepared.json` | `runs/<task>/work/<case>/prepared.json` → `models/<case>/prepared.json` | Direct byte copy (verify SHA-256 + `bin/lca-check` numeric residuals). |
| `runs/run-<id>/<scenario>/native/result.json` | `runs/<task>/work/<case>/result.json` → `models/<case>/result.json` | Direct byte copy (preserves `preparedArtifactSha256` binding). |
| `runs/run-<id>/<scenario>/lcia.json` | `runs/<task>/work/<case>/lcia_25.json` → `models/<case>/calc_lcia.json` | Verify JSON shape matches `calculation result --kind lcia` (`{count, items}` or list) matching `prepared.json` `methodAxes` before copying; do not fabricate missing indicators. |
| `result-card.json` / `result-card.md`, `params.yaml`, `enterprise-context.yaml`, `qa-report.json` | `runs/<task>/work/` public calculation notes → `evidence/` (with method-identifying path/headers screened) | Preserve assumptions, `uncertainty_range`, `evidence_profile`, and `priority_gaps` honestly. |
| `evidence/evidence-index.yaml` (7 rights flags incl. `external_upload_allowed`) | `enterprise/evidence-registry.json` (`lca-evidence-registry/1`) | Translate `external_upload_allowed: false` entries directly so `export-pkg` and `--hygiene` enforce identical exclusion rules. |
| `runs/events.jsonl` + `evidence/acquisition-events.jsonl` | Research-side `record/` & `runs/assets/` (history only) | Keep out of initial-review `lca-delivery-pkg/1` (`timeline: []`); retain raw SHA-256 in operator record for trajectory study. |
| `functional_unit`, `system_boundary`, `method_ref` in `result-card.json` | `manifest.json` (`products`, `boundary`, `indicators`, `models[].stage/scenario`) | Declare **actual** achieved boundary and indicators (e.g. `indicators: ["GWP100"]`), never mislabeling single-indicator PCF as `EF3.1-25`. |

### 4.3 Unmappable Items & Comparability Boundaries (Method vs. System Comparison)

1. **Single-climate `characterized_factor` shortcut vs. full multi-impact LCI**: Biao's `scripts/model_core.py` represents `characterized_factor` leaf nodes via a CF=1 fossil CO₂ exchange valid **only for climate change (GWP)**. It cannot be mapped into full `EF3.1-25` multi-indicator elementary-flow results without changing the model; non-climate impact categories must be reported as uncovered/unmapped rather than zero-filled.
2. **Draft TIDAS catalog metadata omission**: Biao intentionally skips publishing-level TIDAS metadata (`copyright`, `permanentDataSetURI`, reviewers, bilingual symmetry) during local estimation; strict `bin/gate.py` / `dataset model validate` checks will report those schema gaps verbatim.
3. **Internal judge/coach modules**: Biao's `eval/digests/`, `b3ae-independent-eval`, `b3ae-coach-distill`, and `eval/verdicts/` are **excluded** when running Biao as a production method under our three-repo boundary.
4. **Information & tool divergence → System Comparison when unaligned**: Biao bundles `tiangong-kb-{esg,report,patent,textbook}-search`, `BRAVE_API_KEY` web search (`scripts/web_search.py`), `@tiangong-lca/pcr`, and pre-verified local proxy caches (`proxies/tiangong-verified/`, `proxies/literature-processes/`).
   - **Pure Method Comparison** requires aligning information channels, search keys, PCR availability, and background library access across M0, M1, and Biao on shared tasks (e.g. single-product cradle-to-gate PCF).
   - **System Comparison** applies whenever Biao runs with its native extra KB channels, Brave search, PCR reader, or pre-bundled proxy cache; report shared-task quality separately from broader multi-product / multi-impact task coverage.

### 4.4 Minimal Future Adapter Design (Not Executed in This Round)

When integrating Biao in a future experimental run, run Biao untouched inside its own external workspace `<out>/work/` (cloned at pinned commit `0a977bf50d06a2faf6dacc83a856af7fe97ceade` with `task.md` + `inputs/` injected and `blind_judge`/`coach_distill` disabled). After Biao finishes `enterprise_onboarding` + `product_modeling` (`build_and_run.py` + `qa_gate.py`), an operator-side thin transport step will:
1. Archive Biao's `workspace/<ent>/` changes and any custom scripts via `collect-assets` + `trace.py capture`.
2. Map `external_upload_allowed: false` entries from `evidence-index.yaml` into the operator's `record/projects/<proj>/enterprise/evidence-registry.json`.
3. Copy each scenario's `native/{prepared.json,result.json}` + `lcia.json` (verified against `prepared.json` `methodAxes` via `bin/lca-check`) and sanitized `params.yaml` / `result-card.json` into a neutral delivery task using `prepare_method.py stage-files`.
4. Freeze and export with `bin/lca-release` (`--branch experiment`, actual `--boundary` and `--indicator`, `timeline: []`) and record the exact commit SHA + package digest in `record/deliveries/`.
