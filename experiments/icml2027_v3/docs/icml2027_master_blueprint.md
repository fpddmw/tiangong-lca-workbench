# ICML 2027 Master Paper Blueprint (Locked v3.1)

> [!IMPORTANT]
> **Target Track**: ICML 2027 **Application-Driven Machine Learning** (Abstract deadline: Jan 14, 2027; Full paper deadline: Jan 22, 2027; 8 pages + Appendix; mandatory GenAI disclosure & strict double-blind anonymization).
> This document is the single authoritative blueprint (`v3.1`) locking our research thesis, formalization, production-verified mechanisms, de-biased evaluation metrics, and pre-registered experimental protocol (`Exp 1–4C`). **We freeze the research protocol and falsifiable hypotheses here—never the empirical conclusions.**

---

## 1. Title, Core Thesis & Contribution Structure

- **Working Title (Conditional Dual-Title Policy)**:
  > **From Agent Sessions to Scientific Data Production: A Constraint-Governed Multi-Agent Harness for Life Cycle Inventory Databases**
  *(Upgraded title adopted ONLY if `Exp 4B` demonstrates positive held-out cross-task transfer without scientific safety regression: **"Self-Improving Multi-Agent Harnesses for Large-Scale Scientific Data Production: Evidence from Life Cycle Inventory Databases"**; in-text framing consistently uses **Human-Governed Dual-Loop Harness Evolution**, never unverified `L4` unattended RSI.)*

- **Unified Core Thesis (Dual Persistence)**:
  > *When LLM agents operate in a long-lived, continuously growing scientific database rather than resetting after isolated tasks, volatile session cognition fails along two axes: neither scientific modeling commitments nor lessons earned from production failures survive across ephemeral sessions. We present a domain-constraint-governed, human-supervised dual-loop multi-agent harness for Life Cycle Inventory (LCI) databases. In the **Inner Loop**, the harness externalizes ephemeral modeling decisions—physical reference bases, system boundaries, shared-provider write leases, independent review verdicts, and readback operation journals—into persistent, verifiable database ($\mathcal{D}_t$) and control ($\mathcal{R}_t$) state. In the **Outer Loop**, structured production friction ($\mathcal{F}_t$) flows through an independent Maintainer gate that validates candidate method/Skill/code revisions against original failing counterexamples, clean controls, and non-replay invariants under human authorization before promoting $\mathcal{H}^{(k+1)}$ back into active production.*

- **Three Progressive Contributions**:
  1. **01 · Reliable Scientific Data Production (`Exp 1 + Exp 2A`)**: A domain-constraint-governed multi-agent harness solving context loss, semantic-physical non-commutativity, write-after-crash ambiguity, and selective version maintenance over non-unique admissible LCI networks $\mathcal{S}^*$.
  2. **02 · Scalable & Cross-Model Portable Production (`Exp 2B + Exp 3`)**: Demonstrated scaling over non-empty persistent shared databases ($\mathcal{D}_0$ with 64 processes, multi-wave queues $K \le 48$, concurrent workers $W \le 8$) and cross-model portability across frontier coding/reasoning backbones (`GPT-6.2-sol`, `Gemini 4`, `DeepSeek V4.1`, `Claude Opus 5.5`) vs. native orchestrators.
  3. **03 · Continually Improving Production Infrastructure under Human Governance (`Exp 4A–4C`)**: Empirical ledger audit (`3,809` runs, `350` maintenance requests), controlled multi-round cross-task harness evolution (`S1–S6`, distinguishing `Memory`, `Instruction`, `Governed Maintainer`, and `Generic Repair` + cost amortization break-even $N^*$), and historical meta-level replay of triage false-positive elimination, paired with multi-rater blind quality verification.

---

## 2. First-Principles Problem Formalization

### 2.1 Inner Loop: Stateful Production Transition Model
Fixing the current harness version $\mathcal{H}^{(k)}$, production operates continuously over scientific database $\mathcal{D}_t$ and persistent production control state $\mathcal{R}_t$:

$$(\mathcal{D}_{t+1},\ \mathcal{R}_{t+1},\ \mathcal{F}_t) = \mathcal{H}^{(k)}(\mathcal{D}_t,\ \mathcal{R}_t,\ \mathcal{Q}_t,\ \mathcal{E}_t)$$

where:
- $\mathcal{D}_t$: Persistent scientific database state (existing process inventories, elementary/product flows, pinned historical versions, latent legacy defects);
- $\mathcal{R}_t$: Persistent production control state (scope contracts, physical reference bases, shared-provider write leases, structured `prior_review` verdicts, SHA-256 frozen snapshots, header-first remote write journals);
- $\mathcal{Q}_t$: Incoming production mandate (new deliverable build, scenario extension, upstream evidence revision);
- $\mathcal{E}_t$: Authorized multi-source scientific evidence pool;
- $\mathcal{F}_t$: Structured operational friction / failure receipts emitted during execution (`finding` / `runtime-friction`).

### 2.2 Explicit Model Scope & Admissible Solution Set $\mathcal{S}^*$
The algebraic scope targets **single-reference-product, non-negative input-coefficient technology systems** ($A \in \mathbb{R}_{\ge 0}^{n\times n}$, intervention matrix $B \in \mathbb{R}^{m\times n}$, demand family $\{f^{(k)}\}$ with $s^{(k)} = (I-A)^{-1}f^{(k)}$ and $g^{(k)} = Bs^{(k)}$), share-conserving market mixes ($\alpha_i \ge 0,\ \sum_i \alpha_i = 1$), and explicitly partitioned multi-output processes (negative-coefficient system substitution is out of scope). Membership in $\mathcal{S}^*(\mathcal{Q}, \mathcal{D}_0, \mathcal{E})$ enforces:
- **Representational Invariance**: Positive diagonal basis rescaling $A'=DAD^{-1},\ B'=BD^{-1},\ f'=Df$, node renaming, valid duplicate providers statically, and authorized acyclic serial contraction/disaggregation preserve admissibility.
- **Contextual Physics & Repair Semantics**: Mass balance applies conditionally to `full_balance` unit ops; `partial_or_service` and `allocated` processes undergo dimensional homogeneity, positivity, and evidence-interval checks. Evidence-backed repairs and gap resolution are credited; ungrounded fabrication (`HFR`) and cancelling errors are rejected.
- **Cycle Admissibility (4 Dimensions)**: Cyclic feedback loops must satisfy $\rho(A) < 1$, representation-invariant Schur-reduced sensitivity stability over evidence-grounded physical intervals, physical recycle roles, and source-anchored net make-up/bleed/cutoffs.

### 2.3 Inner-Loop Structural Failure Modes
1. **Context Fragility & Non-Atomic Side Effects**: Restarts drop dry/wet or concentration bases; crashed writers leave remote commits with lost local acks.
2. **Semantic-Physical Non-Commutativity**: Distinct-UUID workers satisfy schema checks yet double-count fuel/combustion across process gates.
3. **Evolutionary Propagation Dilemma**: Duplicating shared suppliers misses revisions; blind global sharing corrupts pinned historical/out-of-region baselines.

### 2.4 Outer Loop: Human-Governed Harness Evolution & Complementary Experience Carriers
Across production waves, accumulated friction telemetry $\mathcal{F}_{1:T_k}$ drives governed infrastructure evolution without modifying frozen external scientific evaluators or bypassing remote-write authorization:

$$\mathcal{H}^{(k+1)} = \mathcal{M}_{\text{gov}}\!\left(\mathcal{H}^{(k)},\ \mathcal{F}_{1:T_k},\ \mathcal{V}_{\text{fail+ctrl+safety}},\ \text{Auth}\right)$$

Three explicit governance invariants distinguish stateful production evolution from benchmark prompt/code search:
1. **Dual Validation Before Promotion ($\mathcal{V}_{\text{fail+ctrl+safety}}$)**: Candidate edits must resolve the original failing transcript/case **and** pass clean control cases plus safety probes (confirming gates are fixed, not simply deleted—as shown when pruning over-strict enum gates in `SCM` while keeping missing-evidence rejections intact).
2. **Non-Replay Preservation**: Crash/transfer recovery repairs verify remote commit identity via SHA-256 readback and prohibit replaying already-succeeded remote writes.
3. **Strict Evaluator & Permission Isolation ($\text{Auth}$)**: $\mathcal{M}_{\text{gov}}$ can neither rewrite frozen scientific acceptance specifications nor execute production deployments/upstream merges without human authorization.

**Complementary Experience Carriers (No Forced Replacement)**: Rather than claiming passive Wiki notes are obsolete, we test three complementary persistence mechanisms empirically in `Exp 4B`:
- *Raw Evidence*: Failure receipts, review verdicts, original artifacts;
- *Structured Case Memory (`M1`)*: Retrievable applicability rules, regional/boundary precedents, and counterexamples where deterministic code over-constrains judgment;
- *Procedural Skill Prose (`M2`) vs. Verified Executable Mechanisms (`M3`)*: Domain `SKILL.md` guidance vs. shared CLI/adapter/schema scripts (including *removing* harmful over-constraints).

**Positioning vs. Recent Self-Improving Agents**: Related systems include *Darwin Gödel Machine* (code self-editing via validation benchmarks), *Hyperagents* (joint task/meta-agent editing), *Continual Harness* (online memory/skill/prompt evolution), *WikiSkill* (three-tier experience-to-skill compilation), *Recuris* (meta-agent validated skill updates), and *Harness²* (already cited in our Oct 29, 2026 Design Book Sec. 6.6). We do **not** claim dual-loop meta-maintenance as an abstract algorithmic invention; our contribution is investigating how outer-loop harness evolution must be **governed when persistent external database state, non-replayable remote writes, and scientific accountability exist**, plus historical evidence of meta-level triage refinement.

---

## 3. Constraint-Governed Dual-Loop Harness (Anchored Strictly to Production Code)

All six mechanisms are mapped to inspected files in `tiangong-lca-workbench/bin/` and `htam/bin/` in [01_MECHANISM_IMPLEMENTATION_AUDIT.md](file:///Users/a17919/.gemini/antigravity/brain/e0563b8a-eab7-4043-a05a-b9eb88fa6ef3/scratch/paper-foundation/01_MECHANISM_IMPLEMENTATION_AUDIT.md):

| Mechanism | Concrete Realization & Guarantees | Explicit Technical Boundary |
|---|---|---|
| **1. Persistent Control State & Structured Continuity** | SQLite task/request/return/decision ledger (`harness.sqlite`), `SHA-256` snapshots (`harness_snapshot.py`), structured `prior_review` verdicts (`rounds.py`), WAL-safe session transfer (`session_transfer.py`) | Persists commitments outside agent windows; does not guarantee compliance without downstream checks |
| **2. Work-Package Governance & Shared Write Fence** | Lead task ownership (`central_packages.py`), `FileLock`, pre-write literal CAS admission (`write_authority.py`) | Prevents conflicting mutations on known shared UUIDs; distinct-UUID physical overlaps still require L1/L2 gates |
| **3. Information-Isolated L1 Scientific Review** | Separate read-only `scientific_reviewer` (`review_job.py`, `independent=True`) reading `SHA-256` snapshots + zero-network `sandbox-exec` (`local_check.py`) | Eliminates author confirmation bias; reviewer quality itself is empirically measured |
| **4. L2 Cross-Process Assembly & Interface Gate** | Package-level matrix closure (`check_package_closure.py`, EF 3.1/gap checks) + multi-demand flux & overlap checks | Evaluates inter-process compatibility at assembly time; relies on domain boundary rules |
| **5. Write-Then-Readback & Fail-Closed Recovery** | Header-first operation journal (`native_journal.py`), fail-closed holds (`dsh_auto_resume.py`), `same_body` readback (`delivery_evidence.py`) | Blocks overlapping retries when journal/lease exists; **does NOT claim linearizable ACID zero-duplication if remote commits while local journal & receipt are lost and uncoordinated workers race** |
| **6. Human-Governed Outer-Loop Maintainer & Dual Verification** | Dedicated `maintainer` role (`roles/maintainer.md`), isolated `work-finding` -> `work-claim-finding` -> `work-maintenance-note` (`test_maintenance_pickup.py`), failing+control replay, upstream/local PR gates, SHA-256 locked Skills (`skills-lock.json`) | **Human-supervised**: humans approve maintenance batches & upstream deploys (`work_runs` shows `0` unattended maintainer spawns; formalized SQL `work_knowledge_links` retired to `0` rows while structured `knowledge.md` anchors & `28` locked Skills operate) |

---

## 4. Three-Tier Workloads & De-Biased Evaluation Suite

### 4.1 Four Workload Tiers
| Tier | Composition & Scale | Guardrails | Experiments |
|---|---|---|---|
| **Tier 1A: Dev Calibration** | `2` dev capsules (`c1_v2`, `c2_v2`) under `capsules_v2_dev/` | Frozen early; excluded from formal effectiveness claims | Regression debug only |
| **Tier 1B: Held-Out Benchmark** | **`8` sealed capsules (`H1–H8`)** (`6` migrated v2/internal/external + `H7` real 2023 China LV electricity climate package + `H8` post-Aug 2026 Frontiers CC BY 4.0 CO₂-acetone synthesis) | `SHA-256` `snapshot_manifest.json`; `spoiler_hits == 0` verified | **`Exp 1` & `Exp 3`** |
| **Tier 2: Continuity & Persistent-DB Scaling** | • **`Exp 2A`**: `24` handoff & `Crash-after-Write` scenarios (`commit_ack_lost`, `mid_batch_crash`, `pre_commit_abort`, `stale_lease_contention`)<br>• **`Exp 2B`**: Shared `D0_shared_64.json` (`64` processes incl. `6` pinned + `2` corrupt traps) + `48` deliverable queue ($K \in \{4,12,24,48\},\ W \in \{1,2,4,8\}$) | Spoiler-free quantitative measurement views; whole-DB Leontief solvability (`cond(I-A)`) | **`Exp 2A` & `Exp 2B`** |
| **Tier 3: Production Ledger Audit, Controlled Harness Evolution & Meta-Replay** | • **`Exp 4A`**: Audited `htam` + `workbench` ledgers (`3,809` runs, `350` maintainer requests, `25` SQL-returned requests, `56` returns, `6` PRs)<br>• **`Exp 4B`**: **`6` commit-anchored historical failure families (`S1–S6`)** extracted from real pre-fix commits + linked `H2/H7` end-to-end capsules (`6` families × `2` evolution rounds × `5` arms)<br>• **`Exp 4C`**: Real historical `runtime-friction` / `stop_requested` triage classification & `Apple` session-bloat before/after replay + `36`-item multi-rater expert blind pack + prospective anonymized `workbench` cohort | Strictly `?mode=ro&immutable=1` on real DBs; `Exp 4B` hidden tests sealed under `private/hidden_eval_cases.json` outside `seatbelt_v3` read/write scope | **`Exp 4A`, `4B`, `4C`** & Blind Human Audit |

### 4.2 De-Biased Evaluation Metrics (Inner Loop + Outer Loop)
Inner-loop evaluators preserve all **6 de-biasing rules**: fixed semantic obligations (`Obligation_Adm`), `VSCR_sci` decoupled from `SDR`, diagonal/serial Schur cycle invariance, scale-stabilized intervals, `Extension_Pass` (+ cold-start savings), and behavioral `Dual_Version_Addressability` (`Exact_Scope_Update_Pass`), plus `Qualified Throughput` and `Cost per Qualified Deliverable`.
Outer-loop evolution (`Exp 4B–4C`) reports:
1. **`Failure_Recurrence_Rate`**: Repeat failure rate on unseen same-class scenarios after promotion;
2. **`Held_Out_Transfer_Pass`**: Pass rate on unseen transfer probes;
3. **`Control_Regression_Rate` & `Safety_Gate_Intact_Rate`**: Normal control non-regression AND adversarial anti-bypass survival (confirming fixes did not blindly disable domain checks);
4. **`Recovery_Preservation_Rate`**: Preserving committed external state without duplicate remote replay;
5. **`Improvement_Cost_USD` & Amortization Break-Even ($N^*$)**: Total diagnostic + patch + verification cost amortized across subsequent production tasks ($N^* = \frac{C_{\text{maint}}}{c_{\text{before}} - c_{\text{after}}}$ at matched scientific quality);
6. **`Human_Authorization_Count`** & **`Triage_False_Positive_Rate`** (`Exp 4C`).

---

## 5. Research Questions, Falsifiable Hypotheses & Experimental Portfolio

| RQ | Question | Falsifiable Hypothesis (`H_k`, outcome-neutral) | Primary Experiments |
|---|---|---|---|
| **RQ1** | Why does stateful scientific production fail across sessions? | Single-agent and uncoordinated sessions suffer premise drift, crash-write ambiguity, and cross-gate double counting even with high single-node accuracy. | `Exp 4A`, `Exp 2A` |
| **RQ2** | Under matched budgets, how do constraint-governance modules affect validity and maintenance? | Domain governance (`P4`) improves coupled scientific validity and selective update accuracy vs. `B2+`/`B3+`/`B3+Registry(+Recovery)` with quantifiable governance overhead. | `Exp 1`, `Exp 2A` |
| **RQ3** | How do throughput, cost, and consistency scale with batch size $K$ and concurrency $W$ on persistent DBs? | Persistent-state throughput and global $(I-A)^{-1}$ consistency diverge across baselines and `P4` as $K, W$ scale on `D0=64`. | `Exp 2B`, `Exp 4 (Prospective)` |
| **RQ4** | How do governance benefits vary with task coupling and model/orchestrator families? | Effects vary with interface coupling and transfer across `GPT-6.2-sol`, `Gemini 4`, `DeepSeek V4.1`, `Claude Opus 5.5`, and native systems. | `Exp 1`, `Exp 3` |
| **RQ5 (New)** | Can outer-loop experience improve subsequent production safety/quality without eroding scientific gates, and when is its cost amortized? | Under fixed initial DB $\mathcal{D}_0$ and frozen evaluators, `M3` (Governed Maintainer) vs. `M0` (Frozen), `M1` (Structured Memory), `M2` (Instruction/Skill Evolution), and `Generic Repair` exhibits distinct transfer, gate-safety regression, and break-even amortization profiles across `S1–S6`. | `Exp 4A`, `Exp 4B`, `Exp 4C` |

### Resource Allocation (`Exp 1–4C`)
1. **`Exp 1` (Controlled Primary & Ablations)**: `84` primary (`6` methods `B2..P4` × [`8` `H1–H8` Track A + `6` multi-consumer `H1,H2,H3,H4,H7,H8` `DB_Split`]) + `60` mechanism-module ablations (`P4_no_shared_gov`, `P4_no_l1_review`, `P4_no_l2_gate`, `P4_nl_handoff`, `P4_serial`) on `Codex` (`GPT-6.2-sol`, `xhigh`) = `144` runs.
2. **`Exp 2A & 2B` (Continuity & Persistent Scaling)**: `Exp 2A` (`24` scenarios × `6` methods incl. `B3 + Registry + Recovery` = `144` runs); `Exp 2B` (`D0=64`, $K \in \{4,12,24,48\}$, $W \in \{1,2,4,8\}$ across `B3+Registry+Recovery`, `P4_serial`, `P4` = `36` configurations).
3. **`Exp 3` (Cross-Model & Native Orchestrators)**: `B2+`, `B3+`, `P4` across `Codex`, `AGY_Gemini` (`gemini-4-neon-high`), `DSH`, and targeted coupled slice `AGY_Opus` (`claude-opus-5-5-high` on `H2, H4, H7, H8`), plus `Native_Codex`, `Native_AGY_Gemini`, `Native_AGY_Opus` (`Devin` optional off by default).
4. **`Exp 4A` (Deduplicated Production Evidence Funnel — Zero LLM Runs)**: Six-level deduplicated funnel across `350` requests (`102` `runtime-friction`, `25` SQL-returned requests, `56` returns, `6` PRs) categorized into `6` root-cause families (explicitly isolating `external_uncontrollable_factors`), paired with deep forensic cases (`Luoyang` migration, `SCM` over-constraint removal, `Apple` maintenance bloat).
5. **`Exp 4B` (Controlled Multi-Round Evolution — `6` families × `2` rounds × `5` arms + End-to-End Capsules)**:
   - Historical commit-anchored scenarios: `S1` (`LS` Markdown delivery recovery), `S2` (`SCM` review enum over-constraint vs. safety probe), `S3` (`NG`/`Apple` continuation), `S4` (`CU4`/`Luoyang` non-replay readback preservation), `S5` (`PR #6` multi-result closure), `S6` (`stop` triage false positive).
   - Five equal-budget arms on `Codex` (`GPT-6.2-sol`): `M0_Frozen`, `M1_Memory` (strong structured `CaseMemoryIndex`), `M2_Instruction` (`SKILL.md`/prompt evolution without changing code), `M3_Maintainer` (Engineering Patch + isolated Maintainer Counterexample Verifier + non-replay invariant), and `Generic_Repair` (single coding agent with equal edit/test tools, no isolated Maintainer verification gate). Plus end-to-end validation of final promoted harnesses back inside `H2` / `H7` on fixed $\mathcal{D}_0$.
6. **`Exp 4C` (Meta-Level Triage & Bloat Historical Replay — Deterministic + Annotated Audit)**: Pre-fix (`60d417f038`) vs. post-fix (`beb6df638b` + `2154388bbe` + `cbee9d7`) replay over stratified real `work_runs` (`stop_requested`, `unknown`, real failures) measuring `False_Positive_Alert_Rate` reduction and `True_Fault_Detection_Recall`, plus `Apple` (`9/19 = 47.4%` maint sessions) vs. post-refactor telemetry, alongside the 36-item blind expert audit and prospective `workbench` tracking.

---

## 6. Statistical Analysis & Pre-Experiment Verification Gates

- **Inference Unit & Reporting Honesty**: Capsule/scenario $N$ is the primary unit of inference; never claim statistical power from un-replicated counts, never report `work_returns / requests` (`7.14%`) as closure rate without funnel context, and retain negative findings if `M1/M2` outperform `M3` on scientific judgment scenarios.
- **Five Readiness Gates (All Pre-Flight Verified Before Paid Execution)**:
  - **Gate 1**: Public view `spoiler_hits == 0` and SHA-256 `snapshot_manifest.json` integrity across `H1–H8` (+ Dev `c1_v2, c2_v2`).
  - **Gate 2**: Unit tests (`test_v2_validity.py` + `test_v3_validity.py`) pass cleanly; `36`-item multi-rater pack & kappa scorer verified (`oracle` hidden key isolated).
  - **Gate 3**: All `15` method specs (`v3_methods/specs.json`), `Exp 2A` (`144` dry runs), `Exp 2B` (`36` dry runs), and `Exp 4B` (`S1–S6` evolution dry runs) pass `seatbelt_v3` isolation with zero hidden leakage.
  - **Gate 4**: Deterministic `Exp 4A` deduplicated funnel & `Exp 4C` meta-replay outputs verified read-only (`?mode=ro&immutable=1`); `AGY_Gemini` & `AGY_Opus` live single-turn smoke tests verified (`model_readback`, `metering_complete`, `archived=True`, `isolation=passed`).
  - **Gate 5**: Anonymized prospective schema locked for post-freeze `workbench` deliveries; Codex dispatch slip explicitly approved prior to formal `--run`.
