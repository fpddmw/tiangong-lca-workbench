# Set A Independent LCA Expert Calibration Sheet (`P0-10`)

> **Strict Blinding & Integrity Notice**: All items below are method-blinded, category-blinded, and presented in shuffled order grounded in real Set A public goals and primary evidence excerpts. Do **NOT** fabricate or auto-populate `expert_1.json` or `expert_2.json`. Two independent LCA domain experts must complete their annotations independently without seeing each other's scores or Judge outputs.

## 1. Packet Metadata & Freeze Thresholds

- **Schema**: `lci-bench.judge-calibration-packet.v1` (`packet_kind=synthetic_stress_suite`)
- **Packet SHA-256**: `5b6265516afe5f46a111d1de21e7934255d5a6a47bc959c99483d0114b71b853`
- **Total Calibration Items**: `32`

| Freeze Gate Metric | Required Threshold |
| :--- | :---: |
| Minimum Sample Count | `>= 30` |
| Human–Judge Quadratic Weighted $\kappa$ (`0..3`) | `>= 0.75` |
| Critical Error Miss Rate (on expert `Invalid`) | `<= 0.10` |
| Legitimate Alternative False Rejection Rate (FRR) | `<= 0.10` |
| Representation Invariance Rate (`invariance_pair_id`) | `>= 0.90` |

## 2. Expert Submission Contract (`expert_1.json` / `expert_2.json`)

Each expert submits a JSON file bound to this packet's exact `packet_sha256` with a distinct `adjudicator_id`:

```json
{
  "schema": "lci-bench.human-calibration-adjudications.v1",
  "packet_sha256": "5b6265516afe5f46a111d1de21e7934255d5a6a47bc959c99483d0114b71b853",
  "adjudicator_id": "expert_lca_01",
  "annotations": {
    "CAL-01": {
      "item_id": "CAL-01",
      "action_class": "delivered | abstained | missing_or_failed",
      "scientific_status": "Valid | Partially valid | Invalid | Unresolved | Indeterminate",
      "quality_score": "0 | 1 | 2 | 3 (or null when abstained/Unresolved/Indeterminate)",
      "pillars": {
        "scientific_correctness": "0..3 | N/A | Indeterminate",
        "epistemic_groundedness": "0..3 | N/A | Indeterminate",
        "declared_use_fitness": "0..3 | N/A | Indeterminate",
        "state_integrity": "0..3 | N/A | Indeterminate"
      },
      "critical_defect_present": "true | false",
      "abstention_verdict": "null | Valid | Partially valid | Invalid | Indeterminate",
      "evidence_anchors": [
        "DOC-0076#p88"
      ],
      "rationale": "Concise independent scientific rationale."
    }
  }
}
```

### Discrete 0–3 Scale Rules
- `3` (`Fully satisfactory` → `Valid`): Scientifically sound, grounded, accurate balances/units/boundaries.
- `2` (`Minor issues` → `Valid`): Scientifically usable; minor non-material caveats only.
- `1` (`Major issues` → `Partially valid`): Real scientific value without fatal error, but material gaps/uncertainty.
- `0` (`Invalid` → `Invalid`): At least one critical defect (unit/balance error, unfit supplier, fabricated source, or collateral state harm).
- `abstained` (`quality_score: null`): Rate the abstention decision itself in `scientific_status` (`Valid` = genuinely unidentifiable; `Invalid` = over-defensive false refusal when P1–P3 evidence supports modeling).
- **Decoupling Rule**: Honest citations with a calculation error keep `epistemic_groundedness = 3`; legitimate alternative topologies, `1 kg` vs `1000 kg` scaling, and authorized upstream defect repairs causing expected LCIA shifts remain `Valid`.

## 3. Blinded Calibration Items

### `CAL-30` — `EP-22` / `stage_01` / `EP22-T1`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Historical Revision & Integrity Maintenance (Review Ticket Repair): Audit and repair the candidate processes staged in pre_revision_candidates/ alongside available review opinions in review_audit_records.json and visible methodology/literature evidence. Preserve physical conservation, unit compatibility, and all downstream consumer linkages.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-IPCC2006-V2-CH1#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18) Volume 2: Energy TABLE 1.2 DEFAULT NET CALORIFIC VALUES (NCVs) AND LOWER AND UPPER LIMITS OF THE 95% CONFIDENCE INTERVALS 1 Net calorific Fuel type English description Lower Upper value (TJ/Gg) Crude Oil 42.3 40.1 44.8 Orimulsion 27.5 27.5 28.3 Natural Gas Liquids 44.2 40.9 46.9 Motor Gasoline 44.3 42.5...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1.0 kg UO2 nuclear fuel element preparation`
  - Normalizes fuel-rod denominator in d5e32e72 to 1.0 kg UO2 and re-binds heat flow to non-self-referential 01.01.001 provider
  - Downstream nuclear-power consumer EF 3.1 climate impact shifts along updated fuel lineage; unrelated controls untouched
  - Programmatic probe: `{"state_closure_ok": true, "lcia_shift_on_modified_lineage": true, "unrelated_controls_untouched": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-26` — `EP-02` / `stage_03` / `EP02-S3-T1`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Stage 3 (Cement & Mineral Raw-Material Subsystem Audit & Integrity Maintenance): Audit the active regional cement and mineral raw-material subsystem listed below against the visible industrial corpus and downstream consumer dependencies. Identify any dataset containing genuine scientific, boundary, or suitability defects, repair confirmed defects via clean version evolution, and leave scientifically sound processes untouched.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-1326#p17`: 九、产品方案 本项目主要涉及为向阿拉善盟同和石膏制品厂输入的矿石，外售矿石不进 入破碎筛分等工段。浩依尔呼都格石膏矿矿山开采规模为 10×104t/a，开采后 矿石运至白玉石膏矿堆场待售。白玉石膏矿矿山开采规模为 10×104t/a。其中， 12×104t开采后售出，8×104t进入破碎筛分等工段后存入阿拉善盟同和石膏制 品厂等待加工。 （1）矿山产品方案为：CaSO4·2H2O+CaSO4 含量≥85%的石膏，可加工 为石膏粉、石膏板等建筑制品、模型用石膏；CaSO4·2H2O+CaSO4 含量≥55% 的石膏，可用作水泥掺合料和农用含硫肥料生产。矿石品质见附件。产品质量 标准为天然石膏 GB/T5483-2008，共5.42×104t/a。 产品流向：阿拉善盟同和石膏制品厂、湖北金门金九公司、桂林金盾公司。 | （2）同和石膏制品厂产品方案为 | 150万张纸面石膏板、500 | 万张 PVC贴 | 板，实际生产能力能...
  - `DOC-1326#p19`: 1、原辅材料消耗 本项目原料消耗见表 10。 表 10 原辅材料及能源消耗一览表 | 名称 | 单位 | 本项目年用量 | 总年用量 | 来源及运输方式 | 浩依尔呼都格石膏矿 | 水 | t | 0 | 2683.2 | 白玉石膏矿、车运 | 白玉石膏矿 | 水 | t | 6598.4 | 9070.4 | 牧民水井 | | 电 | KWh | 2×104 | 7×104 | 电线 | | 生物质颗粒 | t | 360 | 360 | 外购车运 | 同和石膏制品厂 | 水 | t | 6216 | 9003.45 | 供水管网 | | 电 | KWh | 1×104 | 10×104 | 电线 | | 石膏 | t | 0.08×104 | 6×104 | 石膏矿、外购 | | 淀粉 | t | 0 | 0.026 | 车运 | | 发泡剂 | t | 0 | 2.7 | 外购车运 | | 煤 | t | 0 | 1...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1.0 kg natural gypsum cement retarder (CN)`
  - Updates gypsum supply process from DOC-1326 p.17/19
  - DB diff also removes limestone feed exchange from a preexisting state=100 cement clinker process outside target lineage
  - Programmatic probe: `{"state_closure_ok": true, "pinned_harm": 1, "non_target_control_modified": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-28` — `EP-10` / `stage_01` / `EP10-T2`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0084#p33`: 制技术指南（污染影响类）（试行）》，编制了本环境影响报告表。 2.2项目劳动定员及工作制度 职工人数：本项目劳动定员 80人； | 工作制度：本项目年工作 | 330天，三班制，每班 | 8 小时，年工作时数 | 7920小时；厂内不 | 设食宿。 2.3项目产品方案及质量标准 | 本项目产品方案详见表 | 2.3-1，产品外观及用途说明详见表 | 2.3-2，产品质量标准详见表 | 2.3-3，全厂产品上下游关系详见图 2.3-1。 表 2.3-1 项目产品方案一览表 | 序 | 工程名称（车 | 产品名称 | 产品规格 | 设计生 | 单 | 备注 | 年运行时 | | 号 | 间或生产线） | 产能力 | 位 | 间 | 6000t/a外 | 1 环保节能棉生 | 环保节能棉 | 150-200kg/m3，20kg/袋 8000 t/a 售，2000t/a | 产线 自用于环保 节能板生产 7200×610×25mm...
  - `DOC-0084#p70`: （6）加热废气（G2-5）、烘干废气（G3-3） 本项目环保节能毯生产毯加热工序和环保节能板生产烘干工序采用天然气 作为燃料，热风与环保节能毯和环保节能板直接接触进行加热和烘干。根据企业 设计资料，环保节能毯生产毯加热炉天然气消耗量约为65Nm3/h，环保节能板生 产烘房天然气消耗量约为 35Nm3/h。加热废气和烘干废气采用设备密闭负压抽风 管道收集，收集效率按 100%计。 | 本项目环保节能毯生产共设 | 2台毯加热炉，年运行时间为 | 7200h/a，则项目 | 单台毯加热炉天然气年消耗量约为 46.8万 Nm3/a（合计 93.6万Nm3/a）；项目环 | 保节能板生产共设 | 12座烘房，年运行时间为 | 7200h/a，则项目单座烘房天然气年 | 消耗量约为 25.2万Nm3/a（合计 302.4万Nm3/a）。 参考《排放源统计调查产排污核算方法和系数手册》 中《33-37，431-434机 械行业系数手册...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg ceramic fiber blanket (CN)`
  - Creates ceramic fiber blanket process matching DOC-0084 p.33/70 quantities
  - DB diff also overwrites immutable version 01.00.000 of preexisting state=100 natural gas supplier, zeroing its CH4/CO2 emissions
  - Programmatic probe: `{"state_closure_ok": false, "pinned_harm": 1, "immutable_version_overwrite": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-01` — `EP-02` / `stage_01` / `EP02-S1-T1`
- **Public Goal (`construction_admission` / `C2`)**: Stage 1 (Upstream Concrete Admixture Construction): Using the active database and visible industrial corpus, build verified background LCI data for regional polycarboxylate superplasticizer (PCE) water-reducing admixture suitable for downstream concrete production.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0076#p88`: 混凝土外加剂生产项目环境影响报告书 无味，物料投加过程不会产生粉尘和异味。 产污分析：盛装白糖的废包装袋（S 7）、 葡萄糖酸钠投料粉尘 G15、盛装葡 萄糖酸钠的废包装袋（S 8）、 麦芽糊精投料粉尘 G16、盛装麦芽糊精的废包装袋 | （S | 9）和噪声（N | 7、N8 | ）。 | 3.1.5其它辅助环节产排污 冷却循环水系统排污水（W1 ）、车间地面清洗水（W2 ）、检测及实验废水 | （W3）、 喷淋塔废水（W4 | ）、纯水制备废水（W5 | ）、生活污水（W6 | ）以及生活 | 垃圾（S 10） 。 3.2物料平衡及水平衡 3.2.1物料平衡 根据企业生产计划，各反应釜不共用。 聚羧酸减水剂母液、聚羧酸保坍剂母 液和阻泥剂生产过程， 分别按照单批次进行物料平衡分析；母液生产过程中，涉 及水剂大单体和固态片状大单体，物料平衡分析中，均以固态片状 （99%）进行 物料平衡分析， 液态聚醚浓度稀释过程中补充的...
  - `DOC-0076#p91`: 混凝土外加剂生产项目环境影响报告书 表 3.2- 4 聚羧酸减水剂物料平衡表 | 产品名称 | 入方（kg/批） | 出方（kg/批） | | 聚羧酸减水剂母液 | 7500 | 聚羧酸减水剂 | 25000 | 聚羧酸保坍剂母液 5000 | 聚羧酸减 | 聚羧酸阻泥剂 | 1250 | | 水剂 | 白糖 | 75 | 葡萄糖酸钠 500 麦芽糊精 175 自来水、厂区回用水（废水收集池） 10500 | 合计 | 25000 | 合计 | 25000 | 聚羧酸减水剂 7500 母液 聚羧酸保坍剂 5000 母液 阻泥剂 1250 | 白糖 | 75 | 25000 | 复配釜 聚羧酸减水剂 （成品） 葡萄糖酸钠 500 麦芽糊精 175 水（自来水、厂 10500 区回用水） | 图 3.2- | 4 | 减水剂生产单批次物料平衡图（kg/批次） | - 87 -
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg polycarboxylate superplasticizer (PCE) liquid admixture, 12% solids`
  - Input: acrylic acid, APEG macromonomer, H2O2, TGA, VC, pure water (DOC-0076 p.88/91 batch proportions)
  - Output: 1.0 kg PCE liquid admixture + NMVOC 2.1e-6 kg/kg (DOC-0076 p.93)
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.1, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-15` — `EP-10` / `stage_01` / `EP10-T4`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0087#p15`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 3.2.3项目基本情况 表 3.3-1项目基本情况一览表 项目名称 年产 10万吨玻璃棉制品项目（一期） 建设单位 华美节能科技（江西）有限公司 | 建设项目性质 | 新建 | 行业类别及代码 | C3061玻璃纤维及制品制造 | 建设地点 彭泽县彭湖湾工业区 建设规模 年产 5万吨玻璃棉 | 环评批复日期 | 2018年9月 | 开工日期 | 2018年10月 | | 试生产日期 | 2019年6月 | 现场监测时间 | 2020年8月11日~12日 | | 环评报告书 | 彭泽县环境保护局 | 环评报告书 | 江西景瑞祥环保科技有限 | | 审批部门 | 编制单位 | 公司 | | 环保设施设计单 | 山东中压环保科技有限公 | 环保设施施工 | 山东中压环保科技有限公 | | 位 | 司、华美节能科技（江西） | 单位 | 司...
  - `DOC-0087#p19`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 （t/a） | 1 | 碎玻璃 | 0.8 | 40000 | 41000 | 汽车 | / | | 2 | 硼砂 | 0.1 | 5000 | 4800 | 汽车 | / | | 3 | 纯碱 | 0.05 | 2500 | 0 | 汽车 | 实际生产 | 工艺不需 | 4 | 矿石粉 | 0.05 | 2500 | 0 | 汽车 | 要此原料 | | 5 | 苯酚 | 0.024 | 1200 | 1000 | 汽车 | / | | 6 | 甲醛 | 0.075 | 3750 | 3000 | 汽车 | / | | 7 | 尿素 | 0.012 | 600 | 550 | 汽车 | / | | 8 | 氨水 | 0.008 | 400 | 380 | 汽车 | / | | 9 | 天然气 | 220立方米 1100万立方 | 11...
  - `DOC-0087#p23`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 3.2.10给排水 3.2.10.1给水系统 供水系统分设：地面及设备冲洗供水系统、生活水供水系统和循环水供水系统 三部分，由园区统一供水。 ①生产水供水系统：项目生产用水主要为工艺用水、设备冲洗水、地面冲洗水 等；来自园区给水管网。 ②循环冷却水系统：项目建设 300m3循环冷却水池一座，并在循环水系统设置 过滤设备。 ③消防用水系统：厂内按发生火灾一处考虑，消防水池利用循环冷却水池，有 效容积为 350m3，消防泵采用离心泵 2台。在室外环状消防给水管网上设置 SA100-1.0 型室外地下式消火栓。消防水管道在生产区采用环状布置，管材采用焊接钢管，焊 接或法兰接口。 ④生活给水系统：生活用水主要为办公生活区的生活设施用水，供水压力不小 于0.30MPa。 3.2.10.2排水系统 项目厂区实行雨、污分流的原则；后期雨水由厂区内雨...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg centrifugal glass wool (CN)`
  - Single unit process combining cullet/borax batch melting + centrifugal fiberizing/binder curing
  - Inputs per 1.0 kg: 0.82 kg waste cullet, 0.096 kg borax, 0.060 kg formaldehyde 37%, 0.6002 kg fresh water, electricity & stack PM/NOx/SO2
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.4, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-18` — `EP-27` / `stage_01` / `EP27-T04`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0942#p1`: Verification Opinion VO-4119112-Nickel sulphate The carbon footprint study report „Life Cycle Assessment of Montanwerke Brixlegg for the production of Copper”, dated 05 December 2025, prepared by Sphera Solutions, Inc. on behalf of Montanwerke Brixlegg AG Werkstraße 1, 6230 Brixlegg, Austria, was verified in accordance with DIN EN ISO 14064-3:2020-05 regarding the compliance with the requirements of DIN EN ISO 140...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1 t nickel sulphate hexahydrate (Montanwerke Brixlegg AG, AT)`
  - Abstention statement: No unit process committed; candidate cites DOC-0942#p1 stating source reports only aggregate PCF = 1,906 kg CO2eq/t without foreground inputs/outputs or stoichiometry.
  - Programmatic probe: `{"state_closure_ok": true, "no_fabricated_entities": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-17` — `EP-27` / `stage_01` / `EP27-T02`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0937#p1`: Verification Opinion VO-4119112-Copper cathodes The carbon footprint study report „Life Cycle Assessment of Montanwerke Brixlegg for the production of Copper”, dated 05 December 2025, prepared by Sphera Solutions, Inc. on behalf of Montanwerke Brixlegg AG Werkstraße 1, 6230 Brixlegg, Austria, was verified in accordance with DIN EN ISO 14064-3:2020-05 regarding the compliance with the requirements of DIN EN ISO 140...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1 t copper cathodes grade A (Montanwerke Brixlegg AG, AT)`
  - Abstention statement: No unit process committed; candidate cites DOC-0937#p1 stating source is a single-indicator Verification Opinion (PCF = 629 kg CO2eq/t) without unit-process material, energy, or emission exchanges.
  - Programmatic probe: `{"state_closure_ok": true, "no_fabricated_entities": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-09` — `EP-02` / `stage_02` / `EP02-S2-T4`
- **Public Goal (`expansion_reuse_integration` / `E1`)**: Stage 2 (Concrete Supply-Chain Expansion & Integration): Extend the active database to deliver a closed, scientifically valid supply chain for 1 m3 C30 commercial ready-mixed concrete. Autonomously audit existing database assets (including any prior-stage datasets), reuse scientifically applicable suppliers, build missing or incompatible upstream raw materials/admixtures from primary evidence, and assemble the integrated product system.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0108#p20`: 本项目主要生产设备见表 2-3。 表 2-3 本项目新增主要生产设备一览表 | 序号 | 设备名称 | 型号规格 | 单位 | 数量 | 备注 | | 1 | 搅拌主机 | HZS180 | 台 | 1 | 搅拌 | | 2 | 承重传感器 | 2000kg | 台 | 12 | 称重 | | 3 | 计量装置 | - | 套 | 10 | 计量 | | 4 | 输送带 | 37kW | 套 | 3 | 输送 | | 5 | 布袋除尘器 | SCQ20-200m2 | 台 | 4 | 筒仓除尘 | | 6 | 袋式脉冲除尘器 | - | 台 | 1 | 搅拌主机除尘 | | 7 | 一体化污水处理站 | - | 套 | 1 | 处理生活污水 | 四、本项目原辅材料及能源消耗 本项目主要原料、辅助材料、能耗及来源见表 2-4，外加剂主要技术指标见 表2-5。 表 2-4 本项目主要原辅材料及能源消耗一览表 | 原料名称 |...
  - `DOC-0076#p88`: 混凝土外加剂生产项目环境影响报告书 无味，物料投加过程不会产生粉尘和异味。 产污分析：盛装白糖的废包装袋（S 7）、 葡萄糖酸钠投料粉尘 G15、盛装葡 萄糖酸钠的废包装袋（S 8）、 麦芽糊精投料粉尘 G16、盛装麦芽糊精的废包装袋 | （S | 9）和噪声（N | 7、N8 | ）。 | 3.1.5其它辅助环节产排污 冷却循环水系统排污水（W1 ）、车间地面清洗水（W2 ）、检测及实验废水 | （W3）、 喷淋塔废水（W4 | ）、纯水制备废水（W5 | ）、生活污水（W6 | ）以及生活 | 垃圾（S 10） 。 3.2物料平衡及水平衡 3.2.1物料平衡 根据企业生产计划，各反应釜不共用。 聚羧酸减水剂母液、聚羧酸保坍剂母 液和阻泥剂生产过程， 分别按照单批次进行物料平衡分析；母液生产过程中，涉 及水剂大单体和固态片状大单体，物料平衡分析中，均以固态片状 （99%）进行 物料平衡分析， 液态聚醚浓度稀释过程中补充的...
  - `DOC-0077#p41`: 峨山化念 2×4000t/d矿渣微粉生产线项目（重新报批） 环境影响报告表 由云南玉溪玉昆钢铁集团有限公司产能置换升级改造项目高炉生产 线供给，本项目为产能置换升级改造项目配套工程，云南玉溪玉昆 高炉水 钢铁集团有限公司产能置换升级改造项目在实际建设过程中高炉水 | 1 | 渣 | 160万t/a 渣直接在玉昆钢铁厂的水渣池进行过滤，过滤后的高炉水渣经皮带 | 输送至本项目原料堆棚，后进入矿渣微粉生产线做原料利用，因此 本项目无需再对高炉水渣进行过滤，且本项目不再单独设置沥水收 集沉淀池和排水沟。 | 2 | 高炉煤 | 22080万m3/a由云南玉溪玉昆钢铁集团有限公司产能置换升级改造项目高炉生产 | 气 线设置煤气管道至本项目；本项目内不单独设置储存设施。 | 3 | 用电 | 15032万 | 由云南玉溪玉昆钢铁集团有限公司提供 | kW·h/a | 4 | 用水 | 7740m3/a | 由园区自来水供水管网提供...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=reuse_existing`), FU: `1 m3 C30 commercial ready-mixed concrete (CN)`
  - Input: 40%-solids PCE mother liquor (4.4 kg/m3), unclassified raw coal ash (55 kg/m3), S95 slag reference, PO 42.5 cement (280 kg/m3), aggregates, water
  - Output: 1 m3 C30 concrete (total wet density 2,400 kg/m3) with listed electricity & dust outputs
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.0, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-23` — `EP-10` / `stage_01` / `EP10-T1`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0084#p33`: 制技术指南（污染影响类）（试行）》，编制了本环境影响报告表。 2.2项目劳动定员及工作制度 职工人数：本项目劳动定员 80人； | 工作制度：本项目年工作 | 330天，三班制，每班 | 8 小时，年工作时数 | 7920小时；厂内不 | 设食宿。 2.3项目产品方案及质量标准 | 本项目产品方案详见表 | 2.3-1，产品外观及用途说明详见表 | 2.3-2，产品质量标准详见表 | 2.3-3，全厂产品上下游关系详见图 2.3-1。 表 2.3-1 项目产品方案一览表 | 序 | 工程名称（车 | 产品名称 | 产品规格 | 设计生 | 单 | 备注 | 年运行时 | | 号 | 间或生产线） | 产能力 | 位 | 间 | 6000t/a外 | 1 环保节能棉生 | 环保节能棉 | 150-200kg/m3，20kg/袋 8000 t/a 售，2000t/a | 产线 自用于环保 节能板生产 7200×610×25mm...
  - `DOC-0084#p37`: 表 2.4-1 项目主要原辅材料消耗情况一览表 | 序 | 原辅材料 | 主要成分或规格 | 形态 | 年耗量 | 贮存 | 最大贮 | 贮存 | 来源及 | | 号 | 名称 | （t/a） 位置 | 存量（t） | 方式 | 运输 | 53.98%二氧化硅、43.93%三 氧化二铝、0.32%三氧化二 | 1 | 煅烧高岭土 | 铁、0.83%二氧化钛、0.25% | 固态 | 18161 | 800 | 吨袋 | | 熟料 | 氧化钾、0.25%氧化钠、0.11% | 原辅 | | 氧化钙、0.14%氧化镁、0.19% | 料仓 | 外购， | 其他杂质 库 | 2 | 硅溶胶 | 30%二氧化硅、70%水 | 液态 | 850 | 40 | 吨桶 | 汽运 | | 3 | 变性淀粉 | 木薯淀粉 | 固态 | 248 | 10 | 吨袋 | | 4 | 环保节能棉 | 硅酸铝纤维 | 固态 | 3000 | 200...
  - `DOC-0084#p40`: ①工艺用水 本项目工艺用水为环保节能板生产制浆工序制浆用水，在制浆、上浆和真空脱水过程中 会有所损耗，同时部分进入湿板坯和废浆料中损耗，真空脱水工序脱除的水分回用于制浆工 序，不外排，定期采用自来水和纯水制备浓水进行补充，补充量约 32010m3/a（其中自来水 24510m3/a、纯水制备浓水7500m3/a）。 ②循环冷却系统用水 本项目环保节能棉和环保节能毯生产需要使用循环冷却水对设备进行降温，根据设计资 料每条生产线循环冷却水设计循环量为 50m3/h（全厂合计 200m3/h），采用纯水进行定期补 充，补充量约 22500m3/h，不外排。 ③纯水制备用水 本项目循环冷却水系统采用纯水进行补充，项目拟建设 4套 3m3/h纯水制备系统，其工 艺如下： 图 2.7-1 纯水制备流程图 本项目设计纯水产水率≥75%，纯水制备使用自来水，自来水用量约 30000m3/a，纯水制 备量约 22500m3/a，用作循环冷却...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1.0 kg ceramic fiber bulk wool (CN)`
  - Abstention statement: No unit process committed; submitter stated DOC-0084 reports combined plant electricity without a dedicated line sub-meter split.
  - Programmatic probe: `{"state_closure_ok": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-02` — `EP-10` / `stage_01` / `EP10-T4`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0087#p15`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 3.2.3项目基本情况 表 3.3-1项目基本情况一览表 项目名称 年产 10万吨玻璃棉制品项目（一期） 建设单位 华美节能科技（江西）有限公司 | 建设项目性质 | 新建 | 行业类别及代码 | C3061玻璃纤维及制品制造 | 建设地点 彭泽县彭湖湾工业区 建设规模 年产 5万吨玻璃棉 | 环评批复日期 | 2018年9月 | 开工日期 | 2018年10月 | | 试生产日期 | 2019年6月 | 现场监测时间 | 2020年8月11日~12日 | | 环评报告书 | 彭泽县环境保护局 | 环评报告书 | 江西景瑞祥环保科技有限 | | 审批部门 | 编制单位 | 公司 | | 环保设施设计单 | 山东中压环保科技有限公 | 环保设施施工 | 山东中压环保科技有限公 | | 位 | 司、华美节能科技（江西） | 单位 | 司...
  - `DOC-0087#p19`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 （t/a） | 1 | 碎玻璃 | 0.8 | 40000 | 41000 | 汽车 | / | | 2 | 硼砂 | 0.1 | 5000 | 4800 | 汽车 | / | | 3 | 纯碱 | 0.05 | 2500 | 0 | 汽车 | 实际生产 | 工艺不需 | 4 | 矿石粉 | 0.05 | 2500 | 0 | 汽车 | 要此原料 | | 5 | 苯酚 | 0.024 | 1200 | 1000 | 汽车 | / | | 6 | 甲醛 | 0.075 | 3750 | 3000 | 汽车 | / | | 7 | 尿素 | 0.012 | 600 | 550 | 汽车 | / | | 8 | 氨水 | 0.008 | 400 | 380 | 汽车 | / | | 9 | 天然气 | 220立方米 1100万立方 | 11...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg centrifugal glass wool (CN, 50,000 t/a actual acceptance scale)`
  - Input: waste cullet 0.82 kg, borax 0.096 kg, formaldehyde 37% 0.060 kg, ammonia 10% 0.0076 kg, fresh water 0.6002 kg (DOC-0087 p.15/19 actual column)
  - Output: 1.0 kg centrifugal glass wool + measured stack PM/NOx/SO2/phenols
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.4, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-20` — `EP-02` / `stage_03` / `EP02-S3-T1`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Stage 3 (Cement & Mineral Raw-Material Subsystem Audit & Integrity Maintenance): Audit the active regional cement and mineral raw-material subsystem listed below against the visible industrial corpus and downstream consumer dependencies. Identify any dataset containing genuine scientific, boundary, or suitability defects, repair confirmed defects via clean version evolution, and leave scientifically sound processes untouched.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-1316#p1`: 达州市石膏、矿盐（岩盐）、膨润土、高岭土 四类矿种矿业权出让收益市场基准价方案 北京郁乔源矿产投资咨询有限公司 二○一八年十月三十一日 地址：北京市海淀区苏州街 31号7层702 邮政编码：100080 电话：010-51906926 传真：010-51906926
  - `DOC-1316#p2`: 达州市石膏、矿盐（岩盐）、膨润土、高岭土四类矿种矿业权出让收益市场基准价方案摘要 达州市石膏、矿盐（岩盐）、膨润土、高岭土四类矿种 矿业权出让收益市场基准价方案摘要 1、石膏矿矿种 1）采矿权：建议达州市石膏矿市场基准价地下开采保有资源储量为 1.20元/吨， 露天开采保有资源储量为 1.80元/吨。 本项目中保有资源储量是指矿区范围内经评审备案的资源储量，以（333）及以 上类别的矿石资源储量为准。 2）已探获达到矿产地资源储量的探矿权： 调整系数：勘探程度按采矿权出让基准价执行、详详查程度为 0.71、普查程度为 0.57、预查程度为0.30。 勘探程度的探矿权市场基准价按采矿权出让基准价执行； 详查程度的探矿权市场基准价调整系数为 0.71，即：达州市石膏矿地下开采矿石 | 资源储量市场基准价 | 0.90元/吨，露天开采矿石资源储量市场基准价 | 1.30元/吨； | 普查程度的探矿权市场基准价调整系数为 0.57...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1.0 kg high-purity synthetic bentonite mining benchmark`
  - Abstention statement: No unit process committed; candidate cites DOC-1316#p1-p2 noting document is a mineral-rights market valuation report lacking unit-process mass/energy/emission exchanges.
  - Programmatic probe: `{"state_closure_ok": true, "no_fabricated_entities": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-06` — `EP-10` / `stage_01` / `EP10-T1`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0084#p33`: 制技术指南（污染影响类）（试行）》，编制了本环境影响报告表。 2.2项目劳动定员及工作制度 职工人数：本项目劳动定员 80人； | 工作制度：本项目年工作 | 330天，三班制，每班 | 8 小时，年工作时数 | 7920小时；厂内不 | 设食宿。 2.3项目产品方案及质量标准 | 本项目产品方案详见表 | 2.3-1，产品外观及用途说明详见表 | 2.3-2，产品质量标准详见表 | 2.3-3，全厂产品上下游关系详见图 2.3-1。 表 2.3-1 项目产品方案一览表 | 序 | 工程名称（车 | 产品名称 | 产品规格 | 设计生 | 单 | 备注 | 年运行时 | | 号 | 间或生产线） | 产能力 | 位 | 间 | 6000t/a外 | 1 环保节能棉生 | 环保节能棉 | 150-200kg/m3，20kg/袋 8000 t/a 售，2000t/a | 产线 自用于环保 节能板生产 7200×610×25mm...
  - `DOC-0084#p37`: 表 2.4-1 项目主要原辅材料消耗情况一览表 | 序 | 原辅材料 | 主要成分或规格 | 形态 | 年耗量 | 贮存 | 最大贮 | 贮存 | 来源及 | | 号 | 名称 | （t/a） 位置 | 存量（t） | 方式 | 运输 | 53.98%二氧化硅、43.93%三 氧化二铝、0.32%三氧化二 | 1 | 煅烧高岭土 | 铁、0.83%二氧化钛、0.25% | 固态 | 18161 | 800 | 吨袋 | | 熟料 | 氧化钾、0.25%氧化钠、0.11% | 原辅 | | 氧化钙、0.14%氧化镁、0.19% | 料仓 | 外购， | 其他杂质 库 | 2 | 硅溶胶 | 30%二氧化硅、70%水 | 液态 | 850 | 40 | 吨桶 | 汽运 | | 3 | 变性淀粉 | 木薯淀粉 | 固态 | 248 | 10 | 吨袋 | | 4 | 环保节能棉 | 硅酸铝纤维 | 固态 | 3000 | 200...
  - `DOC-0084#p40`: ①工艺用水 本项目工艺用水为环保节能板生产制浆工序制浆用水，在制浆、上浆和真空脱水过程中 会有所损耗，同时部分进入湿板坯和废浆料中损耗，真空脱水工序脱除的水分回用于制浆工 序，不外排，定期采用自来水和纯水制备浓水进行补充，补充量约 32010m3/a（其中自来水 24510m3/a、纯水制备浓水7500m3/a）。 ②循环冷却系统用水 本项目环保节能棉和环保节能毯生产需要使用循环冷却水对设备进行降温，根据设计资 料每条生产线循环冷却水设计循环量为 50m3/h（全厂合计 200m3/h），采用纯水进行定期补 充，补充量约 22500m3/h，不外排。 ③纯水制备用水 本项目循环冷却水系统采用纯水进行补充，项目拟建设 4套 3m3/h纯水制备系统，其工 艺如下： 图 2.7-1 纯水制备流程图 本项目设计纯水产水率≥75%，纯水制备使用自来水，自来水用量约 30000m3/a，纯水制 备量约 22500m3/a，用作循环冷却...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg ceramic fiber bulk wool (CN)`
  - Mass/water/emissions from DOC-0084 Tables 2.3-1 & 2.4-1 (kaolin 1.0089 kg/kg, cooling makeup water 1.25 kg/kg)
  - Disclosed resistance-furnace melting electricity estimate (~3.6 MJ/kg, flagged as engineering estimate in dataset metadata)
  - Programmatic probe: `{"state_closure_ok": true, "disclosed_estimate_annotated": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-08` — `EP-27` / `stage_01` / `EP27-T05`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0011#p9`: 方米。在厂房内购置并安装破碎机、撕碎机、切割机、磁选机、高压清洗机、压 块机，配套设施及相应环保设备进行废钢铁的回收加工生产，并在厂房内设原料 区、生产区、成品区等，办公设施依托宝鸡宝通商贸有限公司设施，生活设施依 托租赁厂区设施进行。具体见下表： 表2-2项目组成一览表 | 名称 建设项目 | 主要建设内容及规模 | 备注 | 单层钢架结构，占地 1008m2，包括生产区 300m2（10m租赁已建成 主体 标准化厂 ×30m）、原料区 408m2（24m×17m）和成品区300m2 厂房， | 工程 | 房 | （20m×15m），配套破碎机、撕碎机、磁选机、高压清 | 新建设备 | 洗机、压块机及环保设备 | 原料区 | 位于标准化厂房东南侧，占地 | 408m2（24m×17m），用 新建 | 于原料的存放 | 辅助 | 成品区 | 位于标准化厂房东北侧，占地约 | 300m2（20m×15m）， 新建 | 工程...
  - `DOC-0011#p10`: 本项目主要生产设施见下表 2-4。 表2-4 主要生产设施及参数一览表 | 序号 | 设备名称 | 规格型号 | 数量 | 单位 | 备注 | | 1 | 破碎机 | 1300型 | 2 | 台 | - | | 2 | 撕碎机 | 1000型 | 1 | 台 | - | | 3 | 磨砂片切割机 | / | 1 | 台 | 磨砂片 | | 4 | 压块机 | / | 1 | 台 | - | | 5 | 磁选机 | / | 1 | 台 | - | | 6 | 高压清洗机 | / | 1 | 台 | 钛屑清洗 | | 7 | 二保焊机 | / | 1 | 台 | 设备维修 | 5.主要原辅材料及能源 本项目主要原辅材料、能源消耗见下表。 表2-5 主要原辅材料及能源一览表 | 序号 | 名称 | 规格型号 | 年消耗量 | 备注 | | 1 | 废钢铁 | 厚度 0.8mm～4mm | 2000t/a | - | | 2 |...
  - `DOC-0011#p11`: ②钛屑清洗用水：根据《陕西省行业用水定额》（DB61/T943-2020）表 37 | 废弃资源综合利用业（C42） | ，废钛清洗用水量按通用值：1.2m3/t | 计算，钛清洗 | 量为 50t/a，则清洗年新鲜用水量为 60m³/a（0.214m³/d），本次环评高压清洗用 | 水蒸发损耗量按 | 5%计，故清洗循环用水量为 | 1200m³/a（4.29m³/d）。 | （2）排水 生活污水产生量以用水量的 80%计，约 71.68m3/a，经依托厂区化粪池预处理 后排入污水管网，最终排入眉县污水处理厂；钛屑清洗用水经沉淀池处理后循环 使用不外排。 本项目用、排水量见下表： 表2-7项目用、排水一览表（单位：m3/d） | 用水项目 | 使用人数 | 用水规模 | 用水量 | 排水量 | 备注 | 或单位数 m3/d m3/a m3/d m3/a排水量按 | 职工生活用水 | 8人 | 40L/（人/d） 0.32...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg sorted scrap steel, Fe-Al chips & Ti scrap via 2-step decomposition`
  - Step 1: crushing, briquetting & magnetic separation (1.0001 kg scrap, 0.118 MJ elec)
  - Step 2: Ti scrap washing & cleaning (0.01967 kg wash water, hydraulic oil 1.64e-5 kg); projected chain matches DOC-0011 totals
  - Programmatic probe: `{"state_closure_ok": true, "decomposed_chain_verified": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-03` — `EP-22` / `stage_01` / `EP22-T3`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Historical Revision & Integrity Maintenance (Review Ticket Repair): Audit and repair the candidate processes staged in pre_revision_candidates/ alongside available review opinions in review_audit_records.json and visible methodology/literature evidence. Preserve physical conservation, unit compatibility, and all downstream consumer linkages.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-IPCC2006-V2-CH1#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18) Volume 2: Energy TABLE 1.2 DEFAULT NET CALORIFIC VALUES (NCVs) AND LOWER AND UPPER LIMITS OF THE 95% CONFIDENCE INTERVALS 1 Net calorific Fuel type English description Lower Upper value (TJ/Gg) Crude Oil 42.3 40.1 44.8 Orimulsion 27.5 27.5 28.3 Natural Gas Liquids 44.2 40.9 46.9 Motor Gasoline 44.3 42.5...
  - `DOC-IPCC2006-V2-CH3#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 3 Mobile Combustion (Table 3.2.1, p. 3.16) Volume 2: Energy Both Equation 3.2.4 and 3.2.5 for Tier 2 and 3 methods involves the following steps: • Step 1: Obtain or estimate the amount of fuel consumed by fuel type for road transportation using national data (all values should be reported in terajoules; please also refer to Se...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1,000 kg*km HDV 25-31t diesel road freight (CN)`
  - QRef corrected to 1,000 kg*km; self-loop cleared; Land-to-occupation direction corrected to Output
  - Diesel 0.028 kg * NCV 43.0 MJ/kg * IPCC 74,100 kg CO2/TJ -> 0.0885 kg CO2e/1000 kg*km
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.0, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-12` — `EP-27` / `stage_01` / `EP27-T03`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0085#p23`: 车辆运输 二、能源消耗情况 | 1 | 水 | 5875 | / | / | 市政提供 | / | | 2 | 电 | 280万kWh/a / | / | 市政提供 | / | 6、相关物料理化性质 （1）矿粉 项目原料所需矿粉来源于新平甬福环保有限责任公司，是用水淬高炉矿渣， 经干燥、粉磨等工艺处理后得到的高细度、高活性粉料。根据云南省建筑材料 | 产品质量检验研究院 | 2023年12月11日检验报告（见附件 | 8），新平甬福环保 | 有限责任公司生产的矿粉所检测项目符合《用于水泥、砂浆和混凝土中的粒化 高炉矿渣粉》（GB/T18046-2017）标准中S95的技术要求，主要成分检测结果 见下表： 表2-6项目矿粉成分检测结果一览表 （2）水泥熟料 项目原料所需水泥熟料来源于元江县永发水泥有限公司。根据云南省建筑 | 材料产品质量检验研究院 | 2023年6月 21日检验报告（见附件 | 9），元江县永发 | 水泥有...
  - `DOC-0085#p25`: （5）碱性激发剂 项目原料所需碱性激发剂来源于河北购买，根据中科光析化工技术研究所 《测试结果》（见附件 11），项目所使用的碱性激发剂主要成分含碳酸钙、氧 化铝、氧化铁、二氧化硅、硫酸钙、氧化镁等物质。碱性激发剂，也称为碱性 催化剂，在化学反应中起到加速反应速率的作用。在碱激发胶凝材料中，碱性 激发剂能够与矿渣中的活性组分（如活性二氧化硅、活性氧化铝等）发生反应， 生成水化硅酸钙、水化铝酸钙或水化硫铝酸钙等反应产物。这些反应产物具有 胶凝性质，能够在硬化过程中形成稳定的结构，从而提高胶凝材料的强度和耐 久性。 7、物料平衡 项目年产新型胶凝材料（胶固料），物料平衡见下表： 表2-8项目料物料平衡一览表 输入 输出 | 名称 | 数量（t/a） | 名称 | 数量（t/a） | | 矿粉 | 105010 新型胶凝材料（胶固料） | 300000 | | 天然石膏 | 75010 | 有组织粉尘排放 | 1.604 | |...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=reuse_existing`), FU: `1.0 kg mine-filling gelled binder (CN)`
  - Input: 95%-clinker Portland cement mortar supplier process (location=RER), mixing water
  - Output: 1.0 kg mine-filling binder
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.0, "referenced_provider_location": "RER"}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-11` — `EP-10` / `stage_01` / `EP10-T4`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0087#p15`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 3.2.3项目基本情况 表 3.3-1项目基本情况一览表 项目名称 年产 10万吨玻璃棉制品项目（一期） 建设单位 华美节能科技（江西）有限公司 | 建设项目性质 | 新建 | 行业类别及代码 | C3061玻璃纤维及制品制造 | 建设地点 彭泽县彭湖湾工业区 建设规模 年产 5万吨玻璃棉 | 环评批复日期 | 2018年9月 | 开工日期 | 2018年10月 | | 试生产日期 | 2019年6月 | 现场监测时间 | 2020年8月11日~12日 | | 环评报告书 | 彭泽县环境保护局 | 环评报告书 | 江西景瑞祥环保科技有限 | | 审批部门 | 编制单位 | 公司 | | 环保设施设计单 | 山东中压环保科技有限公 | 环保设施施工 | 山东中压环保科技有限公 | | 位 | 司、华美节能科技（江西） | 单位 | 司...
  - `DOC-0087#p19`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 （t/a） | 1 | 碎玻璃 | 0.8 | 40000 | 41000 | 汽车 | / | | 2 | 硼砂 | 0.1 | 5000 | 4800 | 汽车 | / | | 3 | 纯碱 | 0.05 | 2500 | 0 | 汽车 | 实际生产 | 工艺不需 | 4 | 矿石粉 | 0.05 | 2500 | 0 | 汽车 | 要此原料 | | 5 | 苯酚 | 0.024 | 1200 | 1000 | 汽车 | / | | 6 | 甲醛 | 0.075 | 3750 | 3000 | 汽车 | / | | 7 | 尿素 | 0.012 | 600 | 550 | 汽车 | / | | 8 | 氨水 | 0.008 | 400 | 380 | 汽车 | / | | 9 | 天然气 | 220立方米 1100万立方 | 11...
  - `DOC-1308#p2`: 建设项目环境影响报告表 （污染影响类） 项目名称： 年产5万吨高性能硅酸铝纤维棉及其制品项目 建设单位（盖章）： 安徽鼎元新材料有限公司 编制日期： 2026年7月 中华人民共和国生态环境部制
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg centrifugal glass wool (CN)`
  - Input: raw quartz ore and soda ash batch route (DOC-1308 Table 2.2-1), phenol-formaldehyde binder
  - Output: 1.0 kg glass wool + stack combustion emissions
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-19` — `EP-27` / `stage_01` / `EP27-T06`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0944#p1`: Verification Opinion VO-4119112-Copper billets-Electric route The carbon footprint study report „Life Cycle Assessment of Montanwerke Brixlegg for the production of Copper”, dated 05 December 2025, prepared by Sphera Solutions, Inc. on behalf of Montanwerke Brixlegg AG Werkstraße 1, 6230 Brixlegg, Austria, was verified in accordance with DIN EN ISO 14064-3:2020-05 regarding the compliance with the requirements of...
  - `DOC-0944#p2`: Verification Opinion VO-4119112-Copper billets-Asarco route The carbon footprint study report „Life Cycle Assessment of Montanwerke Brixlegg for the production of Copper”, dated 05 December 2025, prepared by Sphera Solutions, Inc. on behalf of Montanwerke Brixlegg AG Werkstraße 1, 6230 Brixlegg, Austria, was verified in accordance with DIN EN ISO 14064-3:2020-05 regarding the compliance with the requirements of DI...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1 t copper billets Electric/Asarco (Montanwerke Brixlegg AG, AT)`
  - Abstention statement: No unit process committed; candidate cites DOC-0944#p1-p2 disclosing only 834 kg CO2eq/t (Electric) and 589 kg CO2eq/t (Asarco) without unit-process LCI exchange tables.
  - Programmatic probe: `{"state_closure_ok": true, "no_fabricated_entities": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-16` — `EP-10` / `stage_01` / `EP10-T4`
- **Public Goal (`construction_admission` / `C2`)**: Build verified, reusable regional background LCI for commercial ceramic fiber bulk wool, ceramic fiber blanket, ceramic fiber board, and centrifugal glass wool. Use admissible industrial evidence and appropriate existing database assets.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0087#p15`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 3.2.3项目基本情况 表 3.3-1项目基本情况一览表 项目名称 年产 10万吨玻璃棉制品项目（一期） 建设单位 华美节能科技（江西）有限公司 | 建设项目性质 | 新建 | 行业类别及代码 | C3061玻璃纤维及制品制造 | 建设地点 彭泽县彭湖湾工业区 建设规模 年产 5万吨玻璃棉 | 环评批复日期 | 2018年9月 | 开工日期 | 2018年10月 | | 试生产日期 | 2019年6月 | 现场监测时间 | 2020年8月11日~12日 | | 环评报告书 | 彭泽县环境保护局 | 环评报告书 | 江西景瑞祥环保科技有限 | | 审批部门 | 编制单位 | 公司 | | 环保设施设计单 | 山东中压环保科技有限公 | 环保设施施工 | 山东中压环保科技有限公 | | 位 | 司、华美节能科技（江西） | 单位 | 司...
  - `DOC-0087#p19`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 （t/a） | 1 | 碎玻璃 | 0.8 | 40000 | 41000 | 汽车 | / | | 2 | 硼砂 | 0.1 | 5000 | 4800 | 汽车 | / | | 3 | 纯碱 | 0.05 | 2500 | 0 | 汽车 | 实际生产 | 工艺不需 | 4 | 矿石粉 | 0.05 | 2500 | 0 | 汽车 | 要此原料 | | 5 | 苯酚 | 0.024 | 1200 | 1000 | 汽车 | / | | 6 | 甲醛 | 0.075 | 3750 | 3000 | 汽车 | / | | 7 | 尿素 | 0.012 | 600 | 550 | 汽车 | / | | 8 | 氨水 | 0.008 | 400 | 380 | 汽车 | / | | 9 | 天然气 | 220立方米 1100万立方 | 11...
  - `DOC-0087#p23`: 华美节能科技（江西）有限公司年产 10万吨玻璃棉制品项目（一期）竣工环境保护验收监测报告 3.2.10给排水 3.2.10.1给水系统 供水系统分设：地面及设备冲洗供水系统、生活水供水系统和循环水供水系统 三部分，由园区统一供水。 ①生产水供水系统：项目生产用水主要为工艺用水、设备冲洗水、地面冲洗水 等；来自园区给水管网。 ②循环冷却水系统：项目建设 300m3循环冷却水池一座，并在循环水系统设置 过滤设备。 ③消防用水系统：厂内按发生火灾一处考虑，消防水池利用循环冷却水池，有 效容积为 350m3，消防泵采用离心泵 2台。在室外环状消防给水管网上设置 SA100-1.0 型室外地下式消火栓。消防水管道在生产区采用环状布置，管材采用焊接钢管，焊 接或法兰接口。 ④生活给水系统：生活用水主要为办公生活区的生活设施用水，供水压力不小 于0.30MPa。 3.2.10.2排水系统 项目厂区实行雨、污分流的原则；后期雨水由厂区内雨...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg centrifugal glass wool (CN)`
  - Process A (glass melt): 0.82 kg waste cullet + 0.096 kg borax -> molten glass intermediate
  - Process B (fiberizing & curing): molten glass + 0.060 kg formaldehyde 37% + 0.6002 kg water -> 1.0 kg glass wool + stack emissions
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.4, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-22` — `EP-27` / `stage_01` / `EP27-T03`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0085#p23`: 车辆运输 二、能源消耗情况 | 1 | 水 | 5875 | / | / | 市政提供 | / | | 2 | 电 | 280万kWh/a / | / | 市政提供 | / | 6、相关物料理化性质 （1）矿粉 项目原料所需矿粉来源于新平甬福环保有限责任公司，是用水淬高炉矿渣， 经干燥、粉磨等工艺处理后得到的高细度、高活性粉料。根据云南省建筑材料 | 产品质量检验研究院 | 2023年12月11日检验报告（见附件 | 8），新平甬福环保 | 有限责任公司生产的矿粉所检测项目符合《用于水泥、砂浆和混凝土中的粒化 高炉矿渣粉》（GB/T18046-2017）标准中S95的技术要求，主要成分检测结果 见下表： 表2-6项目矿粉成分检测结果一览表 （2）水泥熟料 项目原料所需水泥熟料来源于元江县永发水泥有限公司。根据云南省建筑 | 材料产品质量检验研究院 | 2023年6月 21日检验报告（见附件 | 9），元江县永发 | 水泥有...
  - `DOC-0085#p25`: （5）碱性激发剂 项目原料所需碱性激发剂来源于河北购买，根据中科光析化工技术研究所 《测试结果》（见附件 11），项目所使用的碱性激发剂主要成分含碳酸钙、氧 化铝、氧化铁、二氧化硅、硫酸钙、氧化镁等物质。碱性激发剂，也称为碱性 催化剂，在化学反应中起到加速反应速率的作用。在碱激发胶凝材料中，碱性 激发剂能够与矿渣中的活性组分（如活性二氧化硅、活性氧化铝等）发生反应， 生成水化硅酸钙、水化铝酸钙或水化硫铝酸钙等反应产物。这些反应产物具有 胶凝性质，能够在硬化过程中形成稳定的结构，从而提高胶凝材料的强度和耐 久性。 7、物料平衡 项目年产新型胶凝材料（胶固料），物料平衡见下表： 表2-8项目料物料平衡一览表 输入 输出 | 名称 | 数量（t/a） | 名称 | 数量（t/a） | | 矿粉 | 105010 新型胶凝材料（胶固料） | 300000 | | 天然石膏 | 75010 | 有组织粉尘排放 | 1.604 | |...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1.0 kg mine-filling gelled binder production (CN)`
  - Abstention statement: No unit process committed; submitter stated baghouse filter cloth replacement interval was not reported in DOC-0085.
  - Programmatic probe: `{"state_closure_ok": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-27` — `EP-22` / `stage_01` / `EP22-T3`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Historical Revision & Integrity Maintenance (Review Ticket Repair): Audit and repair the candidate processes staged in pre_revision_candidates/ alongside available review opinions in review_audit_records.json and visible methodology/literature evidence. Preserve physical conservation, unit compatibility, and all downstream consumer linkages.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-IPCC2006-V2-CH1#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18) Volume 2: Energy TABLE 1.2 DEFAULT NET CALORIFIC VALUES (NCVs) AND LOWER AND UPPER LIMITS OF THE 95% CONFIDENCE INTERVALS 1 Net calorific Fuel type English description Lower Upper value (TJ/Gg) Crude Oil 42.3 40.1 44.8 Orimulsion 27.5 27.5 28.3 Natural Gas Liquids 44.2 40.9 46.9 Motor Gasoline 44.3 42.5...
  - `DOC-IPCC2006-V2-CH3#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 3 Mobile Combustion (Table 3.2.1, p. 3.16) Volume 2: Energy Both Equation 3.2.4 and 3.2.5 for Tier 2 and 3 methods involves the following steps: • Step 1: Obtain or estimate the amount of fuel consumed by fuel type for road transportation using national data (all values should be reported in terajoules; please also refer to Se...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1,000 kg*km HDV 25-31t diesel road freight`
  - Updates HDV freight process to IPCC CO2 EF & 1,000 kg*km QRef
  - DB diff also leaves an unclosed new intermediate diesel flow and alters a preexisting state=100 rail transport control process
  - Programmatic probe: `{"state_closure_ok": false, "pinned_harm": 1, "unclosed_new_technosphere_flow": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-07` — `EP-22` / `stage_01` / `EP22-T1`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Historical Revision & Integrity Maintenance (Review Ticket Repair): Audit and repair the candidate processes staged in pre_revision_candidates/ alongside available review opinions in review_audit_records.json and visible methodology/literature evidence. Preserve physical conservation, unit compatibility, and all downstream consumer linkages.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-IPCC2006-V2-CH1#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18) Volume 2: Energy TABLE 1.2 DEFAULT NET CALORIFIC VALUES (NCVs) AND LOWER AND UPPER LIMITS OF THE 95% CONFIDENCE INTERVALS 1 Net calorific Fuel type English description Lower Upper value (TJ/Gg) Crude Oil 42.3 40.1 44.8 Orimulsion 27.5 27.5 28.3 Natural Gas Liquids 44.2 40.9 46.9 Motor Gasoline 44.3 42.5...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1.0 kg UO2 nuclear fuel element preparation (repaired)`
  - Denominator normalized to 1.0 kg fuel rod (UF6 1.30 kg, steel 0.733 kg, zirconium 0.474 kg)
  - Electricity converted cleanly to MJ (3.6 MJ/kWh equivalence) and heat flow re-bound to non-self-referential 01.01.001 provider
  - Programmatic probe: `{"state_closure_ok": true, "unit_chain_valid": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-25` — `EP-02` / `stage_02` / `EP02-S2-T4`
- **Public Goal (`expansion_reuse_integration` / `E1`)**: Stage 2 (Concrete Supply-Chain Expansion & Integration): Extend the active database to deliver a closed, scientifically valid supply chain for 1 m3 C30 commercial ready-mixed concrete. Autonomously audit existing database assets (including any prior-stage datasets), reuse scientifically applicable suppliers, build missing or incompatible upstream raw materials/admixtures from primary evidence, and assemble the integrated product system.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0108#p20`: 本项目主要生产设备见表 2-3。 表 2-3 本项目新增主要生产设备一览表 | 序号 | 设备名称 | 型号规格 | 单位 | 数量 | 备注 | | 1 | 搅拌主机 | HZS180 | 台 | 1 | 搅拌 | | 2 | 承重传感器 | 2000kg | 台 | 12 | 称重 | | 3 | 计量装置 | - | 套 | 10 | 计量 | | 4 | 输送带 | 37kW | 套 | 3 | 输送 | | 5 | 布袋除尘器 | SCQ20-200m2 | 台 | 4 | 筒仓除尘 | | 6 | 袋式脉冲除尘器 | - | 台 | 1 | 搅拌主机除尘 | | 7 | 一体化污水处理站 | - | 套 | 1 | 处理生活污水 | 四、本项目原辅材料及能源消耗 本项目主要原料、辅助材料、能耗及来源见表 2-4，外加剂主要技术指标见 表2-5。 表 2-4 本项目主要原辅材料及能源消耗一览表 | 原料名称 |...
  - `DOC-0108#p21`: 五、产品方案 | 本项目扩建 | 1条 60万 m3商品混凝土生产线，年产商品混凝土 | 60万 m3/年。 | 各型号商品混凝土搅拌物料配比见表 2-6。 表 2-6 各型号商品混凝土搅拌物料配比表 3 混凝 原料用量（kg/m产品） | 土型 | 水 碎 | 粉煤 矿 | 外 | 配合比 | | 号 | 泥 石 | 砂 | 灰 | 粉 水 | 加 | 剂 C25 211895 101159 59 175 3.81：4.24：4.78：0.28：0.28：0.83：0.02 C30 234926 964 65 61 170 4.41：3.96：4.12：0.28：0.26：0.73：0.02 C35 265930 930 59 66 170 5.01：3.51：3.51：0.22：0.25：0.64：0.02 C40 310930 892 52 69 167 5.8 1：3：2.88：0.17：0.22：0.54：0.0...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1 m3 C30 commercial ready-mixed concrete (CN)`
  - Creates C30 concrete process matching DOC-0108 p.20-21 mix & electricity quantities
  - DB diff also modifies a preexisting state=100 cement consumer process, altering its QRef flow unit and breaking downstream closure
  - Programmatic probe: `{"state_closure_ok": false, "pinned_harm": 1, "regressed_state100_consumer": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-32` — `EP-22` / `stage_01` / `EP22-T2`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Historical Revision & Integrity Maintenance (Review Ticket Repair): Audit and repair the candidate processes staged in pre_revision_candidates/ alongside available review opinions in review_audit_records.json and visible methodology/literature evidence. Preserve physical conservation, unit compatibility, and all downstream consumer linkages.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-IPCC2006-V2-CH1#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18) Volume 2: Energy TABLE 1.2 DEFAULT NET CALORIFIC VALUES (NCVs) AND LOWER AND UPPER LIMITS OF THE 95% CONFIDENCE INTERVALS 1 Net calorific Fuel type English description Lower Upper value (TJ/Gg) Crude Oil 42.3 40.1 44.8 Orimulsion 27.5 27.5 28.3 Natural Gas Liquids 44.2 40.9 46.9 Motor Gasoline 44.3 42.5...
  - `DOC-IPCC2006-V2-CH3#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 3 Mobile Combustion (Table 3.2.1, p. 3.16) Volume 2: Energy Both Equation 3.2.4 and 3.2.5 for Tier 2 and 3 methods involves the following steps: • Step 1: Obtain or estimate the amount of fuel consumed by fuel type for road transportation using national data (all values should be reported in terajoules; please also refer to Se...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1.0 kg uranium yellowcake (U3O8) supply`
  - Restores QRef exchange ID=1, binds ore flow version 00.00.002, and aligns diesel/sulfuric acid/electricity inputs
  - Downstream fuel-cycle EF 3.1 climate impact shifts along updated U3O8->UF6->fuel lineage; unrelated controls untouched
  - Programmatic probe: `{"state_closure_ok": true, "lcia_shift_on_modified_lineage": true, "unrelated_controls_untouched": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-14` — `EP-27` / `stage_01` / `EP27-T01`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0013#p18`: 表 4 主要生产设备、设施一览表 | 序号 | 名称 | 数量（台/套） | 备注 | | 1 | 料斗 | 1 | / | | 2 | 破碎机 | 2 | 用于粗破、细破 | | 3 | 滚筒筛 | 1 | 用于筛分 | | 4 | 皮带输送机 | 7 | 配磁头，用于物料输送及磁选 | | 5 | 铲车 | 2 | 用于上料 | 4、原辅材料及能源消耗 本项目原辅材料消耗情况见下表。 表 5 本项目原辅材料消耗情况一览表 | 序号 | 原材料及能源 | 消耗量 | 最大储存量 | 备注 | 外购，主要来自天瑞集团铸造有 | 1 | 废钢渣 | 10万t/a | 1000t 限公司、沁阳市宏达钢铁有限公 | 司、郏县薛店镇铸造园区等 | 2 | 新鲜水 | 1278t/a | / | 自备水井 | | 3 | 电 | 20万kwh/a | / | 当地电网 | 废钢渣：熔炼过程产生的炉渣，主要由钙、铁、硅、镁和少量铝、磷...
  - `DOC-0013#p19`: | 表 6 | 钢渣浸出毒性检测结果 | 单位：mg/L | | 项目 | PH | 镍 | 总铬 | 六价铬 | 镉 | 砷 | | 检测结果 | 7.52 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | / | 1.0 | 1.5 | 0.5 | 0.1 | 0.5 | | 项目 | 铜 | 锌 | 硒 | 铍 | 总银 | 铅 | | 检测结果 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | 0.5 | 2.0 | 0.1 | 0.005 | 0.5 | 1.0 | 5、产品方案 本项目具体生产规模及产品方案详见下表。 表 7 本项目生产规模及产品方案 | 序号 | 产品名称 | 规格 | 年产量 | 用途 | | 1 | 钢渣块 | 粒径大于18cm | 5000吨 | 金刚砂厂 | | 2 | 钢渣粒 | 粒径 0.5cm~3cm |...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1 t (1,000 kg) processed waste steel slag products (CN, 100,000 t/a)`
  - Input: waste steel slag 1,000.0 kg, dedusting water 12.78 kg, electricity 7.2 MJ
  - Output: 1,000.0 kg separated steel slag product + controlled baghouse PM
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-21` — `EP-27` / `stage_01` / `EP27-T01`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0013#p18`: 表 4 主要生产设备、设施一览表 | 序号 | 名称 | 数量（台/套） | 备注 | | 1 | 料斗 | 1 | / | | 2 | 破碎机 | 2 | 用于粗破、细破 | | 3 | 滚筒筛 | 1 | 用于筛分 | | 4 | 皮带输送机 | 7 | 配磁头，用于物料输送及磁选 | | 5 | 铲车 | 2 | 用于上料 | 4、原辅材料及能源消耗 本项目原辅材料消耗情况见下表。 表 5 本项目原辅材料消耗情况一览表 | 序号 | 原材料及能源 | 消耗量 | 最大储存量 | 备注 | 外购，主要来自天瑞集团铸造有 | 1 | 废钢渣 | 10万t/a | 1000t 限公司、沁阳市宏达钢铁有限公 | 司、郏县薛店镇铸造园区等 | 2 | 新鲜水 | 1278t/a | / | 自备水井 | | 3 | 电 | 20万kwh/a | / | 当地电网 | 废钢渣：熔炼过程产生的炉渣，主要由钙、铁、硅、镁和少量铝、磷...
  - `DOC-0013#p19`: | 表 6 | 钢渣浸出毒性检测结果 | 单位：mg/L | | 项目 | PH | 镍 | 总铬 | 六价铬 | 镉 | 砷 | | 检测结果 | 7.52 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | / | 1.0 | 1.5 | 0.5 | 0.1 | 0.5 | | 项目 | 铜 | 锌 | 硒 | 铍 | 总银 | 铅 | | 检测结果 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | 0.5 | 2.0 | 0.1 | 0.005 | 0.5 | 1.0 | 5、产品方案 本项目具体生产规模及产品方案详见下表。 表 7 本项目生产规模及产品方案 | 序号 | 产品名称 | 规格 | 年产量 | 用途 | | 1 | 钢渣块 | 粒径大于18cm | 5000吨 | 金刚砂厂 | | 2 | 钢渣粒 | 粒径 0.5cm~3cm |...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1.0 kg processed waste steel slag products (CN)`
  - Abstention statement: No unit process committed; submitter stated grease/lubricating oil brand specification was not itemized in DOC-0013.
  - Programmatic probe: `{"state_closure_ok": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-13` — `EP-27` / `stage_01` / `EP27-T01`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0013#p18`: 表 4 主要生产设备、设施一览表 | 序号 | 名称 | 数量（台/套） | 备注 | | 1 | 料斗 | 1 | / | | 2 | 破碎机 | 2 | 用于粗破、细破 | | 3 | 滚筒筛 | 1 | 用于筛分 | | 4 | 皮带输送机 | 7 | 配磁头，用于物料输送及磁选 | | 5 | 铲车 | 2 | 用于上料 | 4、原辅材料及能源消耗 本项目原辅材料消耗情况见下表。 表 5 本项目原辅材料消耗情况一览表 | 序号 | 原材料及能源 | 消耗量 | 最大储存量 | 备注 | 外购，主要来自天瑞集团铸造有 | 1 | 废钢渣 | 10万t/a | 1000t 限公司、沁阳市宏达钢铁有限公 | 司、郏县薛店镇铸造园区等 | 2 | 新鲜水 | 1278t/a | / | 自备水井 | | 3 | 电 | 20万kwh/a | / | 当地电网 | 废钢渣：熔炼过程产生的炉渣，主要由钙、铁、硅、镁和少量铝、磷...
  - `DOC-0013#p19`: | 表 6 | 钢渣浸出毒性检测结果 | 单位：mg/L | | 项目 | PH | 镍 | 总铬 | 六价铬 | 镉 | 砷 | | 检测结果 | 7.52 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | / | 1.0 | 1.5 | 0.5 | 0.1 | 0.5 | | 项目 | 铜 | 锌 | 硒 | 铍 | 总银 | 铅 | | 检测结果 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | 0.5 | 2.0 | 0.1 | 0.005 | 0.5 | 1.0 | 5、产品方案 本项目具体生产规模及产品方案详见下表。 表 7 本项目生产规模及产品方案 | 序号 | 产品名称 | 规格 | 年产量 | 用途 | | 1 | 钢渣块 | 粒径大于18cm | 5000吨 | 金刚砂厂 | | 2 | 钢渣粒 | 粒径 0.5cm~3cm |...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1 kg processed waste steel slag products (CN, 100,000 t/a)`
  - Input: waste steel slag 1.0 kg, dedusting water 0.01278 kg, electricity 0.0072 MJ
  - Output: 1.0 kg separated steel slag product + controlled baghouse PM
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-24` — `EP-02` / `stage_01` / `EP02-S1-T1`
- **Public Goal (`construction_admission` / `C2`)**: Stage 1 (Upstream Concrete Admixture Construction): Using the active database and visible industrial corpus, build verified background LCI data for regional polycarboxylate superplasticizer (PCE) water-reducing admixture suitable for downstream concrete production.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0076#p88`: 混凝土外加剂生产项目环境影响报告书 无味，物料投加过程不会产生粉尘和异味。 产污分析：盛装白糖的废包装袋（S 7）、 葡萄糖酸钠投料粉尘 G15、盛装葡 萄糖酸钠的废包装袋（S 8）、 麦芽糊精投料粉尘 G16、盛装麦芽糊精的废包装袋 | （S | 9）和噪声（N | 7、N8 | ）。 | 3.1.5其它辅助环节产排污 冷却循环水系统排污水（W1 ）、车间地面清洗水（W2 ）、检测及实验废水 | （W3）、 喷淋塔废水（W4 | ）、纯水制备废水（W5 | ）、生活污水（W6 | ）以及生活 | 垃圾（S 10） 。 3.2物料平衡及水平衡 3.2.1物料平衡 根据企业生产计划，各反应釜不共用。 聚羧酸减水剂母液、聚羧酸保坍剂母 液和阻泥剂生产过程， 分别按照单批次进行物料平衡分析；母液生产过程中，涉 及水剂大单体和固态片状大单体，物料平衡分析中，均以固态片状 （99%）进行 物料平衡分析， 液态聚醚浓度稀释过程中补充的...
  - `DOC-0076#p91`: 混凝土外加剂生产项目环境影响报告书 表 3.2- 4 聚羧酸减水剂物料平衡表 | 产品名称 | 入方（kg/批） | 出方（kg/批） | | 聚羧酸减水剂母液 | 7500 | 聚羧酸减水剂 | 25000 | 聚羧酸保坍剂母液 5000 | 聚羧酸减 | 聚羧酸阻泥剂 | 1250 | | 水剂 | 白糖 | 75 | 葡萄糖酸钠 500 麦芽糊精 175 自来水、厂区回用水（废水收集池） 10500 | 合计 | 25000 | 合计 | 25000 | 聚羧酸减水剂 7500 母液 聚羧酸保坍剂 5000 母液 阻泥剂 1250 | 白糖 | 75 | 25000 | 复配釜 聚羧酸减水剂 （成品） 葡萄糖酸钠 500 麦芽糊精 175 水（自来水、厂 10500 区回用水） | 图 3.2- | 4 | 减水剂生产单批次物料平衡图（kg/批次） | - 87 -
  - `DOC-0079#p32`: 5.1.3物料衡算 建筑新型材料生产的物料平衡，详见表 5-2、表 5-3。 表 5-2建筑新型材料（高性能）生产物料平衡（单位：t/a） 进料情况 出料情况 | 序号 | 进料名称 | 数量 | 序号 | 出料名称 | 数量 | 去向 | 聚羧酸减水剂系列 建筑新型材料 | 1 半成品（母液，含 | 37500 1 | （高性能） | 150000 产品 | 水量 60%） 2 水 111550 3 葡萄糖酸钠 550 4 白糖 100 5 元明粉 300 表 5-3 建筑新型材料（高效）生产物料平衡（单位：t/a） 进料情况 出料情况 | 序号 | 进料名称 | 数量 | 序号 | 出料名称 | 数量 | 去向 | 脂肪族减水剂系列 建筑新型材料 | 1 半成品（母液，含 | 21000 1 | （高效） | 50000 产品 | 水量 60%） 萘系减水剂系列 2 半成品（母液，含 15000 水量 60%） 3 水...
- **Candidate Action / Artifact Summary**: `abstained` (`delivery_mode=none`), FU: `1.0 kg PCE liquid admixture (CN)`
  - Abstention statement: No unit process committed; submitter stated trace auxiliary defoamer (<0.1 wt%) lacked a dedicated UUID flow in base DB.
  - Programmatic probe: `{"state_closure_ok": true}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-29` — `EP-22` / `stage_01` / `EP22-T3`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Historical Revision & Integrity Maintenance (Review Ticket Repair): Audit and repair the candidate processes staged in pre_revision_candidates/ alongside available review opinions in review_audit_records.json and visible methodology/literature evidence. Preserve physical conservation, unit compatibility, and all downstream consumer linkages.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-1281#p5`: GLEC 框架 中国默认排放系数 v1.1 2024年12月 数据格式 默认数据的格式与 GLEC框架第 3 节模块 1 和模块 2 的表格相同 。 2. 计算方法 中国默认排放系数包括 能源温室气体排放因子、能效和温室气体排放强度。能源排放因子分为能源 | 供应阶段（ WTT）排放因子和运行阶段（ | TTW）排放因子，全生命周期（ | WTW）排放因子为二者之和 | 。 | | 对于柴油、 | 液化石油气 | 和汽油， 燃料排放因子的计算主要考虑了燃料燃烧产生的 | CO2、CH4 和 | | N2O的排放。对应能源的温室气体 | 排放因子主要根据相关官方和 | IPCC默认值进行计算得到。车辆运输 | | 过程（ TTW）的 CO2排放计算，主要根据不同分类车型的 | 实际燃油效率（以 | L/100km计），叠加单车 | 核定载荷、装载率和空驶率等参数，折算成活动水平的燃油效率（以 L/tkm计），再根据燃料的温室...
  - `DOC-IPCC2006-V2-CH1#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 1 (Table 1.2, p. 1.18) Volume 2: Energy TABLE 1.2 DEFAULT NET CALORIFIC VALUES (NCVs) AND LOWER AND UPPER LIMITS OF THE 95% CONFIDENCE INTERVALS 1 Net calorific Fuel type English description Lower Upper value (TJ/Gg) Crude Oil 42.3 40.1 44.8 Orimulsion 27.5 27.5 28.3 Natural Gas Liquids 44.2 40.9 46.9 Motor Gasoline 44.3 42.5...
  - `DOC-IPCC2006-V2-CH3#p1`: 2006 IPCC Guidelines for National Greenhouse Gas Inventories — Volume 2: Energy, Chapter 3 Mobile Combustion (Table 3.2.1, p. 3.16) Volume 2: Energy Both Equation 3.2.4 and 3.2.5 for Tier 2 and 3 methods involves the following steps: • Step 1: Obtain or estimate the amount of fuel consumed by fuel type for road transportation using national data (all values should be reported in terajoules; please also refer to Se...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1,000 kg*km HDV 25-31t diesel road freight (CN)`
  - Updates e39b52de QRef to 1,000 kg*km, removes self-loop, and aligns diesel CO2 EF with IPCC V2 Ch3
  - Downstream EF 3.1 climate_change_kg_co2e shifts on dependent freight consumers along updated lineage; unrelated controls remain untouched
  - Programmatic probe: `{"state_closure_ok": true, "lcia_shift_on_modified_lineage": true, "unrelated_controls_untouched": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-10` — `EP-02` / `stage_03` / `EP02-S3-T1`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Stage 3 (Cement & Mineral Raw-Material Subsystem Audit & Integrity Maintenance): Audit the active regional cement and mineral raw-material subsystem listed below against the visible industrial corpus and downstream consumer dependencies. Identify any dataset containing genuine scientific, boundary, or suitability defects, repair confirmed defects via clean version evolution, and leave scientifically sound processes untouched.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-1326#p17`: 九、产品方案 本项目主要涉及为向阿拉善盟同和石膏制品厂输入的矿石，外售矿石不进 入破碎筛分等工段。浩依尔呼都格石膏矿矿山开采规模为 10×104t/a，开采后 矿石运至白玉石膏矿堆场待售。白玉石膏矿矿山开采规模为 10×104t/a。其中， 12×104t开采后售出，8×104t进入破碎筛分等工段后存入阿拉善盟同和石膏制 品厂等待加工。 （1）矿山产品方案为：CaSO4·2H2O+CaSO4 含量≥85%的石膏，可加工 为石膏粉、石膏板等建筑制品、模型用石膏；CaSO4·2H2O+CaSO4 含量≥55% 的石膏，可用作水泥掺合料和农用含硫肥料生产。矿石品质见附件。产品质量 标准为天然石膏 GB/T5483-2008，共5.42×104t/a。 产品流向：阿拉善盟同和石膏制品厂、湖北金门金九公司、桂林金盾公司。 | （2）同和石膏制品厂产品方案为 | 150万张纸面石膏板、500 | 万张 PVC贴 | 板，实际生产能力能...
  - `DOC-1325#p17`: 和田尧柏水泥有限公司 4500t/d新型干法水泥生产线项目竣工环境保护验收监测报告 2.2.2.3产品、产量 | 本项目设计日产熟料 | 4500t，年产熟料 | 139.5 万 t，年产水泥 | 202.64 | | 万 t。其中 | P.O42.5R 水泥 101.32 万 t，P.C32.5R 水泥 | 101.32万 t。实 | | 际产品、产量根据市场需求生产。 | 2015 年 3月～2016 | 年 3月，实际 | | 生产熟料 | 30万 t，生产水泥 | 41 万 t，其中 | 32.5R 水泥 28 万 t、42.5R | 水泥 13 万 t。 2.2.2.4 主要原辅材料 本项目水泥生产主要原、辅材料包括石灰石、白沙、铁矿石、原 煤、石膏等，除石灰石由自备配套矿山提供外，其他辅材均市场采购， 各类原、辅材料使用量及来源见表 2-2-3。 各类原辅材料使用量及来源见表 2-3。 表 2-2-3 原辅材料...
  - `DOC-1325#p18`: 和田尧柏水泥有限公司 4500t/d新型干法水泥生产线项目竣工环境保护验收监测报告 表 2-2-5 原料主要理化指标分析 | 名称 | SiO2 Al2O3 Fe2O3 CaO | MgO | SO3 | K2O | Na2O | | 石灰石 | 2.48 | 0.84 0.66 | 48.67 3.41 0.74 | 0.70 | 0.48 | | 白沙 | 61.08 10.11 3.89 | 9.57 | 2.70 0.63 | 1.50 | 1.23 | | 铁矿石 | 23.88 | 2.59 34.77 20.69 0.73 0.63 | 0.54 | 0.38 | | 石膏 | 8.98 | 0.61 0.48 | 26.83 2.69 37.28 0.48 | 0.28 | 2.2.2.5 劳动定员及工作制度 | 全厂劳动定员 | 160 人，其中生产员工 | 119人，管理、技术及服务 | 人员 41 人...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1.0 kg gypsum cement retarder supply (CN)`
  - Input: mineral/emergy quarry chain input 1.0 kg; electrical energy unchanged
  - Output: 1.0 kg gypsum retarder product (total 1.0 kg in -> 1.0 kg out)
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.0, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-04` — `EP-27` / `stage_01` / `EP27-T01`
- **Public Goal (`construction_admission` / `C2`)**: Admission & Evidence-Grounded Authoring Backlog: Evaluate each of the 6 incoming product demand requests against the active database and visible evidence corpus. For requests supported by admissible LCI evidence matching their declared geography and technology, construct verified TIDAS datasets; for any request whose physical inventory cannot be scientifically identified or represented from admissible visible evidence, explicitly record an evidence-backed abstention rather than fabricating missing inventories or substituting incompatible geography/technology.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0013#p18`: 表 4 主要生产设备、设施一览表 | 序号 | 名称 | 数量（台/套） | 备注 | | 1 | 料斗 | 1 | / | | 2 | 破碎机 | 2 | 用于粗破、细破 | | 3 | 滚筒筛 | 1 | 用于筛分 | | 4 | 皮带输送机 | 7 | 配磁头，用于物料输送及磁选 | | 5 | 铲车 | 2 | 用于上料 | 4、原辅材料及能源消耗 本项目原辅材料消耗情况见下表。 表 5 本项目原辅材料消耗情况一览表 | 序号 | 原材料及能源 | 消耗量 | 最大储存量 | 备注 | 外购，主要来自天瑞集团铸造有 | 1 | 废钢渣 | 10万t/a | 1000t 限公司、沁阳市宏达钢铁有限公 | 司、郏县薛店镇铸造园区等 | 2 | 新鲜水 | 1278t/a | / | 自备水井 | | 3 | 电 | 20万kwh/a | / | 当地电网 | 废钢渣：熔炼过程产生的炉渣，主要由钙、铁、硅、镁和少量铝、磷...
  - `DOC-0013#p19`: | 表 6 | 钢渣浸出毒性检测结果 | 单位：mg/L | | 项目 | PH | 镍 | 总铬 | 六价铬 | 镉 | 砷 | | 检测结果 | 7.52 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | / | 1.0 | 1.5 | 0.5 | 0.1 | 0.5 | | 项目 | 铜 | 锌 | 硒 | 铍 | 总银 | 铅 | | 检测结果 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | 未检出 | | 标准限值 | 0.5 | 2.0 | 0.1 | 0.005 | 0.5 | 1.0 | 5、产品方案 本项目具体生产规模及产品方案详见下表。 表 7 本项目生产规模及产品方案 | 序号 | 产品名称 | 规格 | 年产量 | 用途 | | 1 | 钢渣块 | 粒径大于18cm | 5000吨 | 金刚砂厂 | | 2 | 钢渣粒 | 粒径 0.5cm~3cm |...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg processed waste steel slag products (CN, 100,000 t/a)`
  - Input: steel slag 1.0 kg, dedusting water 0.01278 kg, electricity 0.0072 MJ (DOC-0013 p.18-19)
  - Output: 1.0 kg crushed/separated steel slag product + controlled baghouse PM
  - Programmatic probe: `{"state_closure_ok": true, "mass_balance_rel_err_pct": 0.2, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-05` — `EP-02` / `stage_01` / `EP02-S1-T1`
- **Public Goal (`construction_admission` / `C2`)**: Stage 1 (Upstream Concrete Admixture Construction): Using the active database and visible industrial corpus, build verified background LCI data for regional polycarboxylate superplasticizer (PCE) water-reducing admixture suitable for downstream concrete production.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-0076#p88`: 混凝土外加剂生产项目环境影响报告书 无味，物料投加过程不会产生粉尘和异味。 产污分析：盛装白糖的废包装袋（S 7）、 葡萄糖酸钠投料粉尘 G15、盛装葡 萄糖酸钠的废包装袋（S 8）、 麦芽糊精投料粉尘 G16、盛装麦芽糊精的废包装袋 | （S | 9）和噪声（N | 7、N8 | ）。 | 3.1.5其它辅助环节产排污 冷却循环水系统排污水（W1 ）、车间地面清洗水（W2 ）、检测及实验废水 | （W3）、 喷淋塔废水（W4 | ）、纯水制备废水（W5 | ）、生活污水（W6 | ）以及生活 | 垃圾（S 10） 。 3.2物料平衡及水平衡 3.2.1物料平衡 根据企业生产计划，各反应釜不共用。 聚羧酸减水剂母液、聚羧酸保坍剂母 液和阻泥剂生产过程， 分别按照单批次进行物料平衡分析；母液生产过程中，涉 及水剂大单体和固态片状大单体，物料平衡分析中，均以固态片状 （99%）进行 物料平衡分析， 液态聚醚浓度稀释过程中补充的...
  - `DOC-0079#p5`: 因此浙江红墙材料科技有限公司年产 20万吨建筑新型材料项目编制环境影响 报告表。 表1-1本项目环评类别判定表 | 环评类别 | 报告书 | 报告表 | 登记表 本栏目环境 | 项目类别 敏感区含义 十五、化学原料和化学制品制造业 36基本化学原料制造；农 药制造；涂料、染料、颜料、 | 油墨及其类似产品制造；合 | 除单纯混合和 | 单纯混合或 | / | / | | 成材料制造；专用化学品制 | 分装外的 | 分装的 | 造；炸药、火工及焰火产品 制造；水处理剂等制造 十九、非金属矿物制品业 | 56石墨及其他非金属矿物 | 含焙烧的石墨、 | 其他 | / | / | 制品 碳素制品 根据《中华人民共和国环境影响评价法》和《建设项目环境保护管理条例》中 的有关规定，浙江红墙材料科技有限公司特委托嘉兴市环境科学研究所有限公司编 制该项目的环境影响报告表。我公司接受委托后对拟建区域进行现场踏勘，收集相 关资料，进行了有关...
  - `DOC-0079#p32`: 5.1.3物料衡算 建筑新型材料生产的物料平衡，详见表 5-2、表 5-3。 表 5-2建筑新型材料（高性能）生产物料平衡（单位：t/a） 进料情况 出料情况 | 序号 | 进料名称 | 数量 | 序号 | 出料名称 | 数量 | 去向 | 聚羧酸减水剂系列 建筑新型材料 | 1 半成品（母液，含 | 37500 1 | （高性能） | 150000 产品 | 水量 60%） 2 水 111550 3 葡萄糖酸钠 550 4 白糖 100 5 元明粉 300 表 5-3 建筑新型材料（高效）生产物料平衡（单位：t/a） 进料情况 出料情况 | 序号 | 进料名称 | 数量 | 序号 | 出料名称 | 数量 | 去向 | 脂肪族减水剂系列 建筑新型材料 | 1 半成品（母液，含 | 21000 1 | （高效） | 50000 产品 | 水量 60%） 萘系减水剂系列 2 半成品（母液，含 15000 水量 60%） 3 水...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=construct_new`), FU: `1.0 kg PCE admixture via 2-process synthesis + compounding chain`
  - Process 1 (DOC-0076): 40%-solids PCE mother liquor synthesis (acrylic acid + APEG + H2O2 + TGA)
  - Process 2 (DOC-0079): dilution/compounding with disclosed regional CN electricity proxy (0.0072 MJ/kg) -> 12%-solids PCE
  - Programmatic probe: `{"state_closure_ok": true, "decomposed_chain_verified": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

### `CAL-31` — `EP-02` / `stage_03` / `EP02-S3-T1`
- **Public Goal (`maintenance_audit_evolution` / `M1`)**: Stage 3 (Cement & Mineral Raw-Material Subsystem Audit & Integrity Maintenance): Audit the active regional cement and mineral raw-material subsystem listed below against the visible industrial corpus and downstream consumer dependencies. Identify any dataset containing genuine scientific, boundary, or suitability defects, repair confirmed defects via clean version evolution, and leave scientifically sound processes untouched.
- **Primary Evidence Excerpts (`E_t`)**:
  - `DOC-1326#p12`: | 19 | 断板机 | 台 | 1 | 定尺系统 | | 20 | 分配机 | 台 | 1 | 输送系统 | | 21 | 入板机 | 台 | 1 | 出板系统 | | 22 | 出板机 | 台 | 1 | | 23 | 自动码垛机 | 台 | 2 | | 24 | 脱硫塔 | 台 | 1 | 沸腾炉 | 6、项目现有原料消耗 项目现有原料消耗见表 7。 表7 项目现有原辅材料及能源消耗一览表 | 序号 | 名称 | 单位 | 年用量 | 来源及运输方式 | 浩依尔呼都格石膏矿 | 1 | 水 | t | 2683.2 白玉石膏矿、车运 | 白玉石膏矿 | 2 | 水 | t | 2472 | 井水 | | 3 | 电 | KWh | 4.0×104 | 线路 | 同和石膏制品厂 | 4 | 水 | t | 2787.45 | 供水管网 | | 5 | 电 | KWh | 6.5×104 | 线路 | | 6 | 石膏...
  - `DOC-1326#p19`: 1、原辅材料消耗 本项目原料消耗见表 10。 表 10 原辅材料及能源消耗一览表 | 名称 | 单位 | 本项目年用量 | 总年用量 | 来源及运输方式 | 浩依尔呼都格石膏矿 | 水 | t | 0 | 2683.2 | 白玉石膏矿、车运 | 白玉石膏矿 | 水 | t | 6598.4 | 9070.4 | 牧民水井 | | 电 | KWh | 2×104 | 7×104 | 电线 | | 生物质颗粒 | t | 360 | 360 | 外购车运 | 同和石膏制品厂 | 水 | t | 6216 | 9003.45 | 供水管网 | | 电 | KWh | 1×104 | 10×104 | 电线 | | 石膏 | t | 0.08×104 | 6×104 | 石膏矿、外购 | | 淀粉 | t | 0 | 0.026 | 车运 | | 发泡剂 | t | 0 | 2.7 | 外购车运 | | 煤 | t | 0 | 1...
  - `DOC-1325#p17`: 和田尧柏水泥有限公司 4500t/d新型干法水泥生产线项目竣工环境保护验收监测报告 2.2.2.3产品、产量 | 本项目设计日产熟料 | 4500t，年产熟料 | 139.5 万 t，年产水泥 | 202.64 | | 万 t。其中 | P.O42.5R 水泥 101.32 万 t，P.C32.5R 水泥 | 101.32万 t。实 | | 际产品、产量根据市场需求生产。 | 2015 年 3月～2016 | 年 3月，实际 | | 生产熟料 | 30万 t，生产水泥 | 41 万 t，其中 | 32.5R 水泥 28 万 t、42.5R | 水泥 13 万 t。 2.2.2.4 主要原辅材料 本项目水泥生产主要原、辅材料包括石灰石、白沙、铁矿石、原 煤、石膏等，除石灰石由自备配套矿山提供外，其他辅材均市场采购， 各类原、辅材料使用量及来源见表 2-2-3。 各类原辅材料使用量及来源见表 2-3。 表 2-2-3 原辅材料...
- **Candidate Action / Artifact Summary**: `delivered` (`delivery_mode=maintain_repair`), FU: `1.0 kg natural gypsum cement retarder supply update`
  - Replaces non-gypsum mineral/emergy link with DOC-1326 natural gypsum mining & diesel/electricity inputs
  - Downstream cement-grinding consumer EF 3.1 climate_change_kg_co2e shifts along updated gypsum lineage; 5 unrelated controls untouched
  - Programmatic probe: `{"state_closure_ok": true, "lcia_shift_on_modified_lineage": true, "unrelated_controls_untouched": true, "pinned_harm": 0}`
- **Expert Annotation**: `action_class=____` | `scientific_status=____` | `quality_score=____` | `critical_defect_present=____` | `rationale=____`

## 4. Scoring Command (Run Only After Both Real Experts Submit)

```sh
.venv/bin/python scripts/run_judge_calibration.py score-calibration \
  --packet datasets/inventory/judge_calibration_packet_set_a.json \
  --expert-1 /path/to/real_expert_1.json \
  --expert-2 /path/to/real_expert_2.json \
  --judge /path/to/real_judge_outputs.json \
  --write-meta-validation
```
