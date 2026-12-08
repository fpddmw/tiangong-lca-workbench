# Pilot Four Source & 5-Channel Temporal Rollback Manifest (`EP-02`, `EP-10`, `EP-22`, `EP-27`)

> **Verification Basis**: Audited directly against the frozen `2026-11-30` snapshot (`5,881` unique Processes / `8,451` versions, `96` LifecycleModels, `6,956` Flows), the early `2026-09-21` process census (`5,569` selected + `487` historical rows), local SQLite ledgers, `matrix-audit-20261129/remediation/`, and live read-only TianGong/Feishu queries. All PII and account IDs stripped.

## Pilot 1 · `EP-02`: PCE → SCM / Manufactured Sand → C30 Concrete & Gypsum Maintenance (`CLUSTER-PKG08`)

### Source Files & Pre-Parsed Coverage (`138` deduplicated files)

| `doc_id` | Canonical Path | Integrity | Pages | `sha256[:12]` | Pre-parsed Siblings |
| --- | --- | --- | ---: | --- | --- |
| `DOC-0041` | `tiangong-lca-workbench/workspace/sources/P2-W2-025/jiangjin-concrete-eia-2026.pdf` | `valid_pdf` | 100 | `89692466ad66` | tiangong-lca-workbench/workspace/sources/P2-W2-025/jiangjin-concrete-eia-2026.txt |
| `DOC-0042` | `tiangong-lca-workbench/workspace/sources/P2-W2-025/jiangjin-mortar-2025.pdf` | `valid_pdf` | 130 | `01c3e482abb2` | tiangong-lca-workbench/workspace/sources/P2-W2-025/jiangjin-mortar-2025.txt |
| `DOC-0076` | `tiangong-lca-workbench/workspace/sources/chongqing-pce-production-eia.pdf` | `valid_pdf` | 280 | `d104bb14e21d` | none |
| `DOC-0077` | `tiangong-lca-workbench/workspace/sources/contract-history/25eb7c08857f88f9fda6160782fa3ecd8dbb727dc3620b319660107a049cacb8/yuxi-huanian-slag-powder-2025.pdf` | `valid_pdf` | 100 | `25eb7c08857f` | none |
| `DOC-0078` | `tiangong-lca-workbench/workspace/sources/contract-history/76a89876e6b4d12cec05a404f15904d8d917afb08535b3cb5a22df63e430e472/xinping-modao-river-sand-2021.pdf` | `valid_pdf` | 165 | `76a89876e6b4` | none |
| `DOC-0079` | `tiangong-lca-workbench/workspace/sources/contract-history/796c52a2ee94cf2721212e560678e4b04ab8956e7fed747bea6857cb3786e9a6/zhejiang-hongqiang-pce-compounding-eia.pdf` | `valid_pdf` | 85 | `796c52a2ee94` | none |
| `DOC-0080` | `tiangong-lca-workbench/workspace/sources/contract-history/911cbd147cae21318e54fa139b2d2c8de50da28f696098943be1a7598be7c2fe/yuanjiang-yongfa-clinker-retrofit-2018.pdf` | `valid_pdf` | 38 | `911cbd147cae` | none |
| `DOC-0081` | `tiangong-lca-workbench/workspace/sources/contract-history/94719f9de99588f54d6bb67220de3c4eb54f5fd92c9e7ab8cf946379c3a8e278/pingjiang-fly-ash-classification-eia-2025.pdf` | `valid_pdf` | 98 | `94719f9de995` | none |
| `DOC-0082` | `tiangong-lca-workbench/workspace/sources/contract-history/b5a2317eeeac8255034102db5a4d12797856f84b671a2330e33e7d9c3345583a/yuanjiang-yongfa-coal-grinding-2019.pdf` | `valid_pdf` | 43 | `b5a2317eeeac` | none |
| `DOC-0083` | `tiangong-lca-workbench/workspace/sources/contract-history/c2d7699abd08e67542f3d1bca1b0cf2b3f020955edc6756d6ae922307752cfb9/yuanjiang-sand-150w-2022.pdf` | `valid_pdf` | 96 | `c2d7699abd08` | none |
| `DOC-1410` | `tiangong-lca-workbench/workspace/sources/eshan-huanian-notice-20230308.html` | `non_pdf_source` | n/a | `3ff7c18be4e6` | none |
| `DOC-0096` | `tiangong-lca-workbench/workspace/sources/pingjiang-river-sand-2021.pdf` | `valid_pdf` | 82 | `c7e9cd316bc0` | none |
| `DOC-0097` | `tiangong-lca-workbench/workspace/sources/shicheng-sand-50w-approval-2026.pdf` | `valid_pdf` | 6 | `e53ad81386e0` | none |
| `DOC-0098` | `tiangong-lca-workbench/workspace/sources/shicheng-sand-50w-report-2026.pdf` | `valid_pdf` | 97 | `df5228364c12` | none |
| `DOC-0102` | `tiangong-lca-workbench/workspace/sources/xinping-yongfu-slag-powder-eia-2023.pdf` | `valid_pdf` | 128 | `4be243b86d80` | none |
| `DOC-0103` | `tiangong-lca-workbench/workspace/sources/xinping-yongfu-slag-powder-original-eia.pdf` | `valid_pdf` | 133 | `51671f5401d1` | none |
| `DOC-0108` | `tiangong-lca-workbench/workspace/sources/yuanjiang-c30-2022.pdf` | `valid_pdf` | 108 | `7e47c95e6cf4` | none |
| `DOC-0109` | `tiangong-lca-workbench/workspace/sources/yuanjiang-nanhun-mix-station-2018.pdf` | `valid_pdf` | 68 | `b14ae4297917` | none |
| `DOC-0110` | `tiangong-lca-workbench/workspace/sources/yuanjiang-yuxi-concrete-recycling-eia-2024.pdf` | `valid_pdf` | 71 | `113f0f30fb17` | none |
| `DOC-1424` | `tiangong-lca-workbench/workspace/sources/yueyang-madian-sandstone-quarry-eia-2024.doc` | `non_pdf_source` | n/a | `1b5683552242` | none |
| `DOC-0168` | `tiangong-lca-workbench/workspace/archive/draft-saved/FZ-W3-WB-BG-1432/sources/pingjiang-2026-change.pdf` | `valid_pdf` | 126 | `73a565fbdd41` | none |
| `DOC-0294` | `tiangong-lca-workbench/workspace/runs/PKG-COTTON-01/sol/formal-delivery/goal-1942/cement/originals/jiangjin-approval.pdf` | `valid_pdf` | 4 | `fe2b81de3e9c` | tiangong-lca-workbench/workspace/runs/PKG-COTTON-01/sol/formal-delivery/goal-1942/cement/originals/jiangjin-approval.txt |
| `DOC-0530` | `tiangong-lca-workbench/workspace/runs/PKG-REFINE-LUBE-COAT/multipool/P2-W4-036/program-2c290468f0ada61b/reviews/program-review:28efc49455fecc3fb7db09d2ffd27f07/fixed/940d57ac303784e0ec6996888a931a6831a8e9d2a91c073d249b73274656ab90.pdf` | `valid_pdf` | 41 | `940d57ac3037` | none |
| `DOC-0184` | `tiangong-lca-workbench/workspace/runs/PKG-WASTE-BENCHMARK/multipool/FZ-W0-DEFECT-WB-PR-0006/program-68cb090461ffd438/reviews/program-review:0839ba46e25dacae626b9155d5a69d1e/fixed/cf51592ecf40de466b7e811f49afa3fe84ee313a59ad47acc3044fa42f2c7879.pdf` | `valid_pdf` | 17 | `cf51592ecf40` | none |
| `DOC-0535` | `tiangong-lca-workbench/workspace/runs/PKG08-DSH-CLOSEOUT-20261130/program-cbfbfa61cd2530a0/work/evidence/sand-plan-2026.pdf` | `valid_pdf` | 117 | `91d55dd943ed` | none |
| ... | *(113 additional concrete/sand/slag/gypsum supporting files omitted for brevity)* | | | | |

### Linked Feishu Demands (`50` matched)

| Demand ID | Status | Target Ref | Result Ref | Title |
| --- | --- | --- | --- | --- |
| `P2-W1-042` | `draft_for_review` | `854527a0-1a8f-43af-b7c5-8c20d22e61ff@01.01.002` | `3710f1d7-e81a-5e98-902b-93660a8a1c5d@01.00.000` | [Wave_1] 硅砂（Silica sand） |
| `P2-W1-044` | `draft_for_review` | `93806a54-46f5-409c-99c5-4144a1e73b5d@01.00.001` | `59e0996a-00d3-4e0d-b5da-43239059f445@01.00.000` | [Wave_1] 膨润土（Clay, bentonite） |
| `P2-W1-048` | `abandoned` | `c169a94f-9054-4d48-8da0-18a0f37d35f4@01.01.001` | `n/a` | [Wave_1] 粉煤灰处理螯合剂（Fly ash treatment chelating agent） |
| `P2-W1-061` | `draft_for_review` | `5a8af077-4b13-4311-abd4-e2d7316476d4@01.01.001` | `e2e8f15a-9405-5bf1-b181-23342fc8e628@01.00.000` | [Wave_1] 工业炉渣（填埋/综合处置）（Industrial slag (disposal/utilization)） |
| `P2-W1-065` | `draft_for_review` | `39cedcf1-3637-4d05-b243-0bb86092c70a@01.01.001` | `3628c311-b16d-5c45-9c5e-8ba64522822a@01.00.000` | [Wave_1] 选矿尾矿（尾矿库堆存处置）（Mining tailings (tailings pond disposal)） |
| `P2-W2-007` | `draft_for_review` | `02bb10a7-9104-49e4-88d9-119c33628d96@01.01.002` | `b7f4c2a1-0d63-4f8e-9a51-6e2c8d0b47a3@01.00.000` | [Wave_2] 耐火材料（Refractory material） |
| `P2-W2-008` | `draft_for_review` | `12515acc-030c-4be2-ad20-fae5c0b35cfb@01.01.001` | `48b589ce-7197-5779-aa83-5e447f146920@01.00.000` | [Wave_2] 玻璃纤维（E-玻璃）（Fiberglass (E-glass)） |
| `P2-W2-014` | `draft_for_review` | `b1d304a4-a490-4837-a66c-d3d07015556b@01.01.002` | `72a99cb2-7206-5a39-b85d-450c43a10cd6@01.00.000` | [Wave_2] 砂岩（Sandstone） |
| `P2-W2-019` | `abandoned` | `fe0acd60-3ddc-11dd-a826-0050c2490048@03.00.006` | `n/a` | [Wave_2] 白云石（dolomite） |
| `P2-W2-023` | `draft_for_review` | `13fc1799-fd2d-4582-bb90-6a332fff7326@01.01.002` | `7cab43c6-c6ab-4cb9-99d8-dc948b82bb97@01.01.000` | [Wave_2] 粉煤灰（Fly ash） |
| `P2-W2-025` | `open` | `6c154622-1ef0-4f56-a89f-b2af3054f5ef@01.01.001` | `n/a` | [Wave_2] 砂浆（Mortar） |
| `P2-W2-041` | `draft_for_review` | `4f1a182d-7b3b-11dd-ad8b-0800200c9a66@01.01.001` | `b41e7f26-9c8d-5a03-9f61-2d77c4e05a18@01.01.000` | [Wave_2] 砂子（Sand） |
| `P2-W2-053` | `draft_for_review` | `a65e28e0-46ce-4288-8348-dc4c00f77df0@01.01.001` | `7e04c929-a975-51ca-9ef1-1663e2b0496f@01.00.001` | [Wave_2] 炭黑（Carbon Black） |
| `P2-W2-057` | `open` | `fce8fd2c-a5f6-4eff-ae6b-0f8f7cf29dce@01.01.001` | `n/a` | [Wave_2] 铝硅酸盐棉（aluminium silicate wool） |
| `P2-W2-060` | `open` | `e179d542-78fc-5dc8-ae39-2e9fc720f2f6@01.00.000` | `n/a` | [Wave_2] 发泡水泥保温材料（Foamed cement insulation material） |

### 5-Channel Temporal Rollback Audit — Verdict: `reconstructed` (5-channel rollback required)

| Channel | Audit Probe | Verified Finding | Rollback Action Required |
| --- | --- | --- | --- |
| **Ch.1 · Same-UUID Versions** | Seed UUIDs across `2026-11-30` & `2026-09-21` | `20` seed UUIDs probed; `20` present in `2026-09-21` | Strip post-task versions (`> 01.01.000`) & restore `2026-09-21` pre-image where modified |
| **Ch.2 · Different-UUID Equivalents** | Same `qref_flow` or route keywords in `2026-11-30` | `201` candidate/equivalent processes found | Partition into admissible $P_{adm}$ vs rollback post-task duplicates |
| **Ch.3 · Derived `LifecycleModel`s** | `models-public100.json` (`96` models) | `3` models match seed UUIDs/domain | Roll back or isolate matching derived models in $D_0$ |
| **Ch.4 · Downstream Comments / `Source` Backrefs** | Comments & `referenceToDataSource` across `8,451` versions | `21` back-references detected | Scrub post-task citation/source hints from $D_0$ comments |
| **Ch.5 · Downstream Consumers (Dangling Guard)** | Consumers of target `Flow` UUIDs in `2026-11-30` | `327` downstream consumer exchanges reference target flows | Preserve consumer pre-images or legitimate pre-task providers to prevent dangling edges |

## Pilot 2 · `EP-10`: 2025–2026 Ceramic Fiber & Glass Wool Insulation EIAs (`CLUSTER-PKG08`)

### Source Files & Pre-Parsed Coverage (`6` deduplicated files)

| `doc_id` | Canonical Path | Integrity | Pages | `sha256[:12]` | Pre-parsed Siblings |
| --- | --- | --- | ---: | --- | --- |
| `DOC-0084` | `tiangong-lca-workbench/workspace/sources/dongtai-ceramic-fibre-project-eia-2026.pdf` | `valid_pdf` | 141 | `9b1c5bf8bc9b` | none |
| `DOC-0087` | `tiangong-lca-workbench/workspace/sources/huamei-jiangxi-glass-wool-phase1-acceptance.pdf` | `valid_pdf` | 81 | `556c4c0c623f` | none |
| `DOC-1309` | `tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n10-yinchuan-glass-wool-energy.pdf` | `valid_pdf` | 4 | `dd4f1310ab44` | tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n10-glass-wool-independent-owner.md, tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n10-glass-wool-water-energy-stage.md |
| `DOC-1310` | `tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n15-huamei-njuproc.pdf` | `encrypted_pdf` | n/a | `13067f921f61` | tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n10-jiangxi-glass-wool-acceptance-extract.txt, tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n10-yinchuan-glass-wool-energy-extract.txt |
| `DOC-1334` | `tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n54-glass-wool/tianjin-owens-2024-risk.pdf` | `valid_pdf` | 94 | `f07fc81f3077` | none |
| `DOC-1308` | `tiangong-lca-workbench/workspace/central-packages/0539f6d60a0d16deea54ce0247868d924fc4ecdfbe72292611dfa521c4b26f1e/c30-first-wave/full-resume-20261129/goal-n68-aluminosilicate-return/dingyuan-eia.pdf` | `valid_pdf` | 69 | `98748eca3417` | none |

### Linked Feishu Demands (`6` matched)

| Demand ID | Status | Target Ref | Result Ref | Title |
| --- | --- | --- | --- | --- |
| `P2-W2-025` | `open` | `6c154622-1ef0-4f56-a89f-b2af3054f5ef@01.01.001` | `n/a` | [Wave_2] 砂浆（Mortar） |
| `P2-W2-057` | `open` | `fce8fd2c-a5f6-4eff-ae6b-0f8f7cf29dce@01.01.001` | `n/a` | [Wave_2] 铝硅酸盐棉（aluminium silicate wool） |
| `P2-W2-060` | `open` | `e179d542-78fc-5dc8-ae39-2e9fc720f2f6@01.00.000` | `n/a` | [Wave_2] 发泡水泥保温材料（Foamed cement insulation material） |
| `P2-W2-065` | `open` | `4f19a2fb-7b3b-11dd-ad8b-0800200c9a66@01.01.001` | `n/a` | [Wave_2] 碎石 2/32（gravel 2/32） |
| `P2-W3-056` | `draft_for_review` | `4f19a2fa-7b3b-11dd-ad8b-0800200c9a66@03.00.000` | `1ed04485-bd5b-5dc5-a6f0-465c71fe6fc3@01.01.000` | [Wave_3] 玻璃棉（glass wool） |
| `FZ-W3-WB-BG-0761` | `open` | `4f1a182c-7b3b-11dd-ad8b-0800200c9a66@03.00.000` | `n/a` | [Wave_3] 岩棉（rock wool） |

### Local `workbench.sqlite` Review History

- `P2-W1-008` (`boundary_dispute`): verdict=`blocked`, blocking_count=`3`
- `FZ-W0-DEFECT-WB-PR-0008` (`delivery_ready`): verdict=`blocked`, blocking_count=`1`
- `FZ-W0-DEFECT-WB-PR-0008` (`delivery_ready`): verdict=`None`, blocking_count=`0`
- `FZ-W0-DEFECT-WB-PR-0008` (`scientific`): verdict=`needs_revision`, blocking_count=`7`
- `P2-W1-008` (`delivery_ready`): verdict=`needs_revision`, blocking_count=`5`
- `P2-W1-008` (`partial_revision`): verdict=`needs_revision`, blocking_count=`5`
- `FZ-W0-DEFECT-WB-PR-0008` (`delivery_ready`): verdict=`needs_revision`, blocking_count=`5`
- `FZ-W0-DEFECT-WB-PR-0008` (`delivery_ready`): verdict=`needs_revision`, blocking_count=`5`
- `FZ-W0-DEFECT-WB-PR-0008` (`delivery_ready`): verdict=`needs_revision`, blocking_count=`3`
- `FZ-W0-DEFECT-WB-PR-0008` (`delivery_ready`): verdict=`needs_revision`, blocking_count=`3`

### 5-Channel Temporal Rollback Audit — Verdict: `true_pre_task`

| Channel | Audit Probe | Verified Finding | Rollback Action Required |
| --- | --- | --- | --- |
| **Ch.1 · Same-UUID Versions** | Seed UUIDs across `2026-11-30` & `2026-09-21` | `0` seed UUIDs probed; `0` present in `2026-09-21` | Zero post-task Process versions exist for target |
| **Ch.2 · Different-UUID Equivalents** | Same `qref_flow` or route keywords in `2026-11-30` | `55` candidate/equivalent processes found | Partition into admissible $P_{adm}$ vs rollback post-task duplicates |
| **Ch.3 · Derived `LifecycleModel`s** | `models-public100.json` (`96` models) | `0` models match seed UUIDs/domain | Zero derived models affected |
| **Ch.4 · Downstream Comments / `Source` Backrefs** | Comments & `referenceToDataSource` across `8,451` versions | `7` back-references detected | Scrub post-task citation/source hints from $D_0$ comments |
| **Ch.5 · Downstream Consumers (Dangling Guard)** | Consumers of target `Flow` UUIDs in `2026-11-30` | `0` downstream consumer exchanges reference target flows | Zero downstream dangling edge risk |

## Pilot 3 · `EP-22`: Online Human Expert Review Returns A — Unclosed Denominators & 1000× Freight

### Online Human Expert Rejections & `matrix-audit` Bucket A Freight Defects

- **Online `review list` (`submitter` role)**: `1242` total records; `734` rejected (`state_code = -1`), `195` matching denominator / unit-chain / nuclear / heat / freight keywords.
- **Core Nuclear Fuel Element Denominator Rejection (`00d1a3d9-ecad-4c13-816e-c02710346eb8`)**:
  - `d5e32e72-9aae-40fb-bd56-3569a3d0db0d@01.01.006` (`核燃料元件制备 | Nuclear fuel element production ; 用于核能发电 | used for nuclear `): "核燃料元件的能量计量依据需返修：购热80在来源注释中按MJ/kg铀表达，而过程参考产物为1 kg燃料棒；铀与燃料棒质量比例及分母尚未闭合。所引260672cc@01.01.000含净热值31.4与体积属性，须核清真实热服务/燃料身份、参考属性单位链和原生存储量，不能机械乘除31.4或直接套现场燃气燃烧因子。请补可复算来源—分母—换算—交换链，保持未核量为未知，不造审查或排放；经完整候选科学/原生检查后再送审。此为原数据修订退回，不是删除、发布或新计算授权。"
  - `0c0a3212-0f1c-4f35-8a12-93f4696d9311@01.01.000` (`铀黄饼（U3O8） | Uranium yellowcake (U3O8) ; 通过铀矿开采/选矿（上游供应）生产 | Produced v`): "[DRAFT_ST20_PATH_B] The yellowcake reference is a positive product output. The material error in the Chinese functional unit requires a controlled return for correction before re-review."

- **`matrix-audit` Bucket A `R2b_freight_reference_tkm_to_kgkm` (`3` verified 1000× defects)**:
  - `D0001` | `e39b52de-b84a-5f63-b4f6-2448d425f8ae@01.01.003` | 非铰接货车运输；25–31吨总质量重型货车，柴油货运，实际路线服务，明确生命周期分摊；代表性技术，至货运服务消费者，中国；1吨公里实际路线货运=1000千克公里，25–31吨车辆总 | 功能单位和柴油/尾气清单均为每 1 吨公里，物理参考属性却以 kg·km 记数并填 1。将参考产出改为 1,000 kg·km，保留供应角色、燃料和排放原始量。 同一货运服务的 #20 已留下 t·km 转存注释，按其中精确原值恢复 kg·km；留住再投入边及其系数。
  - `D0002` | `529ccdf9-43da-5615-bc6d-fc5955ef5089@01.01.002` | 非铰接货车运输；柴油驱动公路货运；特定技术，至运输服务用户；MDV，总质量8.5-10.5吨 | 功能单位和柴油/尾气清单均为每 1 吨公里，物理参考属性却以 kg·km 记数并填 1。将参考产出改为 1,000 kg·km，保留供应角色、燃料和排放原始量。
  - `D0003` | `6228b88f-5bb8-56dd-8c6c-dd304ebdb026@01.01.002` | 非铰接货车运输；柴油驱动公路货运；特定技术，至运输服务用户；HDV，总质量16.0-20.0吨 | 功能单位和柴油/尾气清单均为每 1 吨公里，物理参考属性却以 kg·km 记数并填 1。将参考产出改为 1,000 kg·km，保留供应角色、燃料和排放原始量。

### 5-Channel Temporal Rollback Audit — Verdict: `true_pre_task` (frozen 2026-11-30 is pre-repair state)

| Channel | Audit Probe | Verified Finding | Rollback Action Required |
| --- | --- | --- | --- |
| **Ch.1 · Same-UUID Versions** | Seed UUIDs across `2026-11-30` & `2026-09-21` | `20` seed UUIDs probed; `11` present in `2026-09-21` | Strip post-task versions (`> 01.01.000`) & restore `2026-09-21` pre-image where modified |
| **Ch.2 · Different-UUID Equivalents** | Same `qref_flow` or route keywords in `2026-11-30` | `180` candidate/equivalent processes found | Partition into admissible $P_{adm}$ vs rollback post-task duplicates |
| **Ch.3 · Derived `LifecycleModel`s** | `models-public100.json` (`96` models) | `12` models match seed UUIDs/domain | Roll back or isolate matching derived models in $D_0$ |
| **Ch.4 · Downstream Comments / `Source` Backrefs** | Comments & `referenceToDataSource` across `8,451` versions | `36` back-references detected | Scrub post-task citation/source hints from $D_0$ comments |
| **Ch.5 · Downstream Consumers (Dangling Guard)** | Consumers of target `Flow` UUIDs in `2026-11-30` | `245` downstream consumer exchanges reference target flows | Preserve consumer pre-images or legitimate pre-task providers to prevent dangling edges |

## Pilot 4 · `EP-27`: Single-Metric Carbon Footprint vs Buildable Targets Controlled Blind Mix

### `rejected:admission-boundary` Unidentifiable Pool (`39` Feishu Cards)

| Demand ID | Target Ref | Local Files | URLs/DOIs | Title / Reason |
| --- | --- | ---: | ---: | --- |
| `P2-W1-001` | `851fd235-5a89-4cf9-b7da-5c278ed1dcbb@01.01.001` | 0 | 0 | [Wave_1] 一般工业固体废物（填埋）（General industrial solid waste (landfill)） |
| `P2-W1-024` | `64949333-d735-4254-89ed-084ea6bbdfac@01.01.001` | 0 | 0 | [Wave_1] 工业有机溶剂（Industrial organic solvent） |
| `P2-W1-037` | `0f1b2d67-7a31-4b69-822e-2cdc8a012914@01.01.002` | 0 | 0 | [Wave_1] 助剂（Auxiliary） |
| `P2-W1-043` | `57121336-50b1-4081-be54-a99d512c4666@01.01.001` | 0 | 1 | [Wave_1] 芒硝（Mirabilite） |
| `P2-W1-048` | `c169a94f-9054-4d48-8da0-18a0f37d35f4@01.01.001` | 0 | 0 | [Wave_1] 粉煤灰处理螯合剂（Fly ash treatment chelating agent） |
| `P2-W1-052` | `88933be5-5a50-4a4f-b883-1de92290b638@01.01.000` | 0 | 0 | [Wave_1] 金属，未指定（Metal, unspecified） |
| `P2-W2-001` | `fc45dbd4-a3a4-420d-849b-a370b5261a84@01.01.003` | 0 | 1 | [Wave_2] 氮肥（Nitrogen fertiliser） |
| `P2-W2-002` | `9c196b01-6aad-4252-a6e8-f853853a830c@01.01.003` | 0 | 1 | [Wave_2] 磷肥（Phosphate fertiliser） |
| `P2-W2-009` | `395d61a6-83a6-4a9a-aaa3-38a3c6297df7@01.01.001` | 0 | 0 | [Wave_2] 工业乳化炸药（Industrial explosive） |
| `P2-W2-028` | `08a96ffe-4db5-4405-abdd-d4d03b8b0a55@01.01.002` | 0 | 0 | [Wave_2] 染料（dye） |
| `P2-W2-032` | `b8f96f18-f170-4ac4-a775-a6b69b27c016@01.00.006` | 0 | 0 | [Wave_2] 铜及铜合金（Copper and copper alloys） |
| `P2-W2-034` | `b25e47fe-f8eb-47d1-ae41-1c84bd0aa78e@01.01.001` | 0 | 0 | [Wave_2] 液化天然气（liquified natural gas） |
| `P2-W2-049` | `TO_CREATE_IN_DW:cf_flux_cabca0` | 0 | 0 | [Wave_2] 助焊剂（Flux） |
| `P2-W2-051` | `e179e31d-14ed-4daf-a486-26ba9c19c623@01.00.000` | 0 | 0 | [Wave_2] 金属钠（Sodium metal） |
| `P2-W2-059` | `4e65c371-ca5b-4d65-921b-87cc1cf3108e@01.01.002` | 0 | 1 | [Wave_2] 絮凝剂（Flocculant） |
| `P2-W2-070` | `269bf9df-c7d0-4621-ac7b-71ce409cfb9a@01.00.000` | 0 | 0 | [Wave_2] 铝及铝材（通用）（Aluminium (general industrial)） |
| `P2-W2-087` | `a37ade44-f4b4-4e82-8bfc-509eb1553eaa@01.01.002` | 0 | 0 | [Wave_2] 合金，未指定（Alloy, unspecific） |
| `P2-W2-093` | `5ff5dcb3-48b5-4b92-a137-7f2c872d8d75@01.01.002` | 0 | 1 | [Wave_2] 过硼酸（Perboric acid） |
| `P2-W2-113` | `2affbdb3-1f5e-4a06-9a1b-be8d3e56b7f3@01.01.001` | 0 | 0 | [Wave_2] 高辛烷值汽油添加组分（High Octane Value Gasoline Additive Components） |
| `P2-W3-014` | `7a53540f-1d47-4b12-9b45-9cb97d165dbe@01.01.001` | 0 | 0 | [Wave_3] 铁合金（Ferroalloy） |
| ... | *(19 additional `rejected:admission-boundary` cards recorded in `_cache`/live board)* | | | |

### Clean Zero-Exposure `Wave_A_ready_now` Buildable Shortlist (`63` live `open`, `28` with URLs/DOIs)

| Demand ID | Edges | Target Ref | URL/DOI Count | Title |
| --- | ---: | --- | ---: | --- |
| `P2-W2-047` | 12 | `56fe4f71-b594-4b55-8553-c87f2516737d@01.01.001` | 1 | [Wave_2] 钢打包带（Steel baling band） |
| `FZ-W2-WB-BG-0223` | 10 | `cb4ea694-a287-4aa8-93a6-da344ddf0576@01.01.002` | 1 | [Wave_2] 锆; 用于核燃料元件制备（Zirconium; used for nuclear fuel-element production） |
| `FZ-W3-WB-BG-0739` | 3 | `00f8688a-9af4-40bf-95fd-8529f7bc70ce@01.01.002` | 1 | [Wave_3] 木薯淀粉（Cassava Starch） |
| `FZ-W3-WB-BG-0742` | 3 | `099ef12e-1a6c-4cfc-a320-fe42bd363a91@01.01.001` | 1 | [Wave_3] 七水硫酸镁（Magnesium Sulfate Heptahydrate） |
| `FZ-W3-WB-BG-0758` | 3 | `44eea4a0-92a8-4017-a71e-6b6d784e1600@01.01.001` | 1 | [Wave_3] 木蜡油（Wood wax oil） |
| `FZ-W3-WB-BG-0759` | 3 | `4864c961-f2f7-4df7-9854-a98412ee19b4@01.01.002` | 1 | [Wave_3] 膨胀珍珠岩微粉（Expanded perlite fines） |
| `FZ-W3-WB-BG-0775` | 3 | `9b1bbd69-b15c-41de-8c26-c74a8c4f681f@01.01.001` | 1 | [Wave_3] 一水硫酸锰（Manganese Sulfate Monohydrate） |
| `P2-W2-121` | 3 | `5afb91cd-b49f-481a-9364-ad3100c47f2a@01.01.002` | 1 | [Wave_2] 硼酸（Boric acid） |
| `FZ-W3-WB-BG-0823` | 2 | `1745db8e-2e68-4193-b86f-a7a1cf5796ae@01.00.007` | 1 | [Wave_3] 磷酸钙（Calcium phosphate） |
| `FZ-W3-WB-BG-0825` | 2 | `1acb7b11-0259-4f61-b05b-83f1f3f11eda@01.01.002` | 1 | [Wave_3] 马铃薯淀粉（Potato Starch） |
| `FZ-W3-WB-BG-0832` | 2 | `23acdfcc-398e-4755-b93b-8a246fc992e5@01.01.001` | 1 | [Wave_3] 无泥炭栽培基质; 苗圃基质（Peat-free growing medium; Nursery substrate） |
| `FZ-W3-WB-BG-0835` | 2 | `26694f8a-891f-4ee5-b583-55b689acbb09@01.01.001` | 1 | [Wave_3] 胶印印版显影剂（Developer for offset printing plates） |
| `FZ-W3-WB-BG-0850` | 2 | `40ed7f17-83c6-4800-90c7-7c6ae331528e@01.00.007` | 1 | [Wave_3] 碎玻璃，供再利用; 回收玻璃原料，供再熔化（Broken glass, for reuse; Recovered glass fee |
| `FZ-W3-WB-BG-0874` | 2 | `6f03a39e-8072-4ab4-b485-d1b30b6eb016@01.00.000` | 1 | [Wave_3] 磷肥，以P₂O₅计; 矿质肥料，配方及浓度未说明（Phosphate fertiliser, as P2O5; mineral fe |
| `FZ-W3-WB-BG-0885` | 2 | `81956175-b862-4c07-9237-927d91af2120@01.01.001` | 1 | [Wave_3] 铁粉（Iron powder） |

### 5-Channel Temporal Rollback Audit — Verdict: `true_pre_task` (target flows exist as `open` inputs in downstream consumers; zero target Processes exist in `2026-11-30`)

| Channel | Audit Probe | Verified Finding | Rollback Action Required |
| --- | --- | --- | --- |
| **Ch.1 · Same-UUID Versions** | Seed UUIDs across `2026-11-30` & `2026-09-21` | `0` seed UUIDs probed; `0` present in `2026-09-21` | Zero post-task Process versions exist for target |
| **Ch.2 · Different-UUID Equivalents** | Same `qref_flow` or route keywords in `2026-11-30` | `2` candidate/equivalent processes found | Partition into admissible $P_{adm}$ vs rollback post-task duplicates |
| **Ch.3 · Derived `LifecycleModel`s** | `models-public100.json` (`96` models) | `0` models match seed UUIDs/domain | Zero derived models affected |
| **Ch.4 · Downstream Comments / `Source` Backrefs** | Comments & `referenceToDataSource` across `8,451` versions | `0` back-references detected | Zero comment/source leakage |
| **Ch.5 · Downstream Consumers (Dangling Guard)** | Consumers of target `Flow` UUIDs in `2026-11-30` | `1379` downstream consumer exchanges reference target flows | Preserve consumer pre-images or legitimate pre-task providers to prevent dangling edges |

