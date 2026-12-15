# Phase 1 Benchmark Capability Matrix (Layer 2 Neutral vs Layer 3 TianGong)

- Initial DB snapshot SHA-256 (identical across both arms): `36cf11bbcc903013ac4e7af564b8e241a10cde893ba5e76a4cd0e97c45e29e12`
- Stage fixture: `set_a/EP-27/stage_01`

## 1. Materialized Workspace Comparison (`Generic-Native` vs `TianGong-Native`)

| Layer | Mounted Path / Artifact | Generic-Native | TianGong-Native |
|---|---|---|---|
| Layer 2 (Shared Neutral) | `tools/workspace/src/cli.ts` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `tools/workspace/src/validate.ts` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `schemas/tidas/tidas_processes.json` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `schemas/tidas/tidas_flows.json` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `schemas/tidas/tidas_data_types.json` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `schemas/review-verdict.schema.json` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `docs/neutral/DATABASE_OBJECTS_AND_FIELDS.md` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `docs/neutral/WORKSPACE_CLI_AND_FORMAT.md` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `docs/neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `.toolchain/node/bin/node` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `.venv/bin/node` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `.venv/bin/lci-ws` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `AGENTS.md` | Mounted | Mounted |
| Layer 2 (Shared Neutral) | `STAGE_PROMPT.md` | Mounted | Mounted |
| Layer 3 (TianGong Method) | `tools/ts/src/cli.ts` | Absent | Mounted |
| Layer 3 (TianGong Method) | `tools/skill_cli/run-cli.mjs` | Absent | Mounted |
| Layer 3 (TianGong Method) | `.toolchain/tiangong-lca` | Absent | Mounted |
| Layer 3 (TianGong Method) | `.venv/bin/tiangong-lca` | Absent | Mounted |
| Layer 3 (TianGong Method) | `.venv/bin/tiangong-lci-tools` | Absent | Mounted |
| Layer 3 (TianGong Method) | `skills` | Absent | Mounted |
| Layer 3 (TianGong Method) | `.agents/skills` | Absent | Mounted |
| Layer 3 (TianGong Method) | `.control/flow-guardrails.json` | Absent | Mounted |
| Layer 3 (TianGong Method) | `.control/policy.json` | Absent | Mounted |
| Layer 3 (TianGong Method) | `docs/SHARED_TOOLING_GUIDE.md` | Absent | Mounted |
| Layer 3 (TianGong Method) | `docs/PRINCIPLES_AND_DATA_RULES.md` | Absent | Mounted |

## 2. Core Profile Capability Flags (`ParadigmSpec.workspace_capabilities`)

| Profile | `mount_workspace_cli` | `mount_tiangong_tools` | `mount_tiangong_skills` | `mount_skill_references` | `mount_scientific_feedback` |
|---|---|---|---|---|---|
| `Generic-Native` | `True` | `False` | `False` | `False` | `False` |
| `TianGong-Tool-Only` | `True` | `True` | `False` | `False` | `True` |
| `TianGong-Native-Stock` | `True` | `True` | `True` | `False` | `True` |
| `TianGong-Native-NoScientificFeedback` | `True` | `True` | `True` | `True` | `False` |
| `TianGong-Native` | `True` | `True` | `True` | `True` | `True` |
| `TianGong-Native-Audit` | `True` | `True` | `True` | `True` | `True` |
| `NoOp` | `False` | `False` | `False` | `False` | `False` |

## 3. Counts & Prompt Neutrality

- `schemas/tidas/*.json`: Generic-Native = `18`, TianGong-Native = `18`
- `docs/neutral/*.md`: Generic-Native = `3`, TianGong-Native = `3`
- Mounted `skills/`: Generic-Native = `0`, TianGong-Native = `25`
- `.venv/bin/node` symlink target: Generic-Native = `../../.toolchain/node/bin/node`, TianGong-Native = `../../.toolchain/node/bin/node`
- Retired domain modeling hints in `STAGE_PROMPT.md`: Generic-Native = `[]`, TianGong-Native = `[]`
