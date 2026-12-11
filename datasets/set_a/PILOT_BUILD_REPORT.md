# Set-A Non-Toy Pilot Build & Verification Report

## 1. Toy Artifacts Cleaned
- Deleted all 4 cropped `d0/` directories (`EP-02/d0`, `EP-10/d0`, `EP-22/d0`, `EP-27/d0`) and legacy `d0_rollback_manifest.json` files.
- Deleted `scripts/materialize_d0.py` (cropped neighborhood extractor).
- Deleted all 4 synthetic cheat-sheet `DOC-EP*.md` files (`DOC-EP02-GYPSUM-COMPATIBILITY.md`, `DOC-EP22-AUDIT-FREIGHT.md`, `DOC-EP22-REV-NUCLEAR.md`, `DOC-EP27-GENERIC-DOSSIER.md`) and purged them from `corpus/catalog.json` and `visible_corpus_docs.json`.

## 2. Full `5,881`-Process Declarative 5-Channel Rollback Specs (`d0_rollback_spec.json`)
Each episode now references the shared full `2026-11-30` frozen master (`5,881` unique process UUIDs / `8,451` process versions / `6,956` flows / `96` lifecycle models / `25` EF 3.1 LCIA methods) via declarative 5-channel rollback overlays (`0` new dangling model-process references):

| Episode | Temporality | Surviving Unique Procs | Surviving Versions | Models | New Dangling Refs |
| :--- | :--- | ---: | ---: | ---: | ---: |
| EP-02 (stage_01) | `reconstructed` | 5881 | 8450 | 96 | 0 |
| EP-02 (stage_02) | `reconstructed` | 5881 | 8450 | 96 | 0 |
| EP-02 (stage_03) | `reconstructed` | 5881 | 8451 | 96 | 0 |
| EP-10 | `true_pre_task` | 5881 | 8451 | 96 | 0 |
| EP-22 | `true_pre_task` | 5881 | 8450 | 96 | 0 |
| EP-27 | `true_pre_task` | 5881 | 8451 | 96 | 0 |

## 3. Authentic `[Page N]` Primary Corpora (100% PDF-Matched)
| Episode | Corpus Docs | Total Parsed Pages | Key Added / Verified Sources |
| :--- | ---: | ---: | :--- |
| EP-02 | 10 | 1120 | `DOC-0076` (280p), `DOC-0079` (85p), `DOC-0077` (100p), `DOC-0081` (98p), `DOC-0083` (96p), `DOC-0108` (108p), `DOC-0041` (100p), `DOC-1326` (70p), `DOC-1325` (94p), `DOC-1316` (89p) |
| EP-10 | 5 | 389 | `DOC-0084` (141p), `DOC-0087` (81p), `DOC-1308` (2p), `DOC-1309` (3p), `DOC-1334` (162p) |
| EP-22 | 3 | 12 | `DOC-1281` (10p GLEC China v1.1), `DOC-IPCC2006-V2-CH1` (1p), `DOC-IPCC2006-V2-CH3` (1p) + 3 real pre-revision candidate JSONs in `EP-22/public_task/pre_revision_candidates/` |
| EP-27 | 6 | 195 | `DOC-0011` (42p), `DOC-0013` (63p), `DOC-0085` (86p), `DOC-0937` (1p), `DOC-0942` (1p), `DOC-0944` (2p) |

## 4. Locked Set-A Target Roster (Exact `19` Targets = `16` Buildable + `3` Unidentifiable)
- Total Episodes: `4` | Total Stages: `6` | Total Targets: `19` (`16` buildable/repair + `3` verified single-indicator unidentifiable).
- `EP-02` (`K=3: C2 -> E1 -> M1`): `6` targets (`EP02-S1-T1` PCE, `EP02-S2-T1` S95 slag, `EP02-S2-T2` fly ash, `EP02-S2-T3` manufactured sand/gravel, `EP02-S2-T4` C30 concrete, `EP02-S3-T1` `584dbd8e` autonomous diagnosis & compatibility maintenance).
- `EP-10` (`K=1: C2`): `4` targets (`EP10-T1` bulk wool, `EP10-T2` blanket, `EP10-T3` board, `EP10-T4` glass wool).
- `EP-22` (`K=1: M1`): `3` targets (`EP22-T1` `d5e32e72` nuclear fuel element, `EP22-T2` `0c0a3212` uranium yellowcake, `EP22-T3` `e39b52de` HDV 25–31 t diesel freight).
- `EP-27` (`K=1: C2`, neutral interleaved IDs): `6` targets (`EP27-T01` slag, `EP27-T02` Cu cathodes AT, `EP27-T03` binder, `EP27-T04` Ni sulphate AT, `EP27-T05` scrap Fe/Al/Ti, `EP27-T06` Cu billets AT).

## 5. Verification Gates Summary
- **Toy-Artifact Cleanup Check**: `0` cropped `d0/` directories, `0` `DOC-EP*.md` files.
- **Programmatic Helper State-Gate Regression**: `28 / 28` matched `expected_state_gate_ok` via `lci_bench.state_gate.check_state_closure`.
- **Public-Goal Spoiler Scan**: `0` spoiler leaks or `EP27-B/U` label leaks across all `public_goal.json` files (`Set A` + `EP-23R`).
- **Temporally-Scoped Open Corpus**: Default runs mount temporally filtered clean open pool (`oracle_hint_doc_ids` stored strictly under `private_eval/`).
- **Double-Blind & PII Hygiene Scan**: `0` violations across all generated deliverables under `experiments/pilot_datasets/`.
