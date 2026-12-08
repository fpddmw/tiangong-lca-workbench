# Six-State G1-G4 Evaluator Quantitative Meta-Validation (`P0-08`, `P0-09`, `P1-13`)

Generated directly by running `lci_bench.g1_g4_evaluator.evaluate_fixture` over all **28** real `Set A` fixtures (`EP-02`, `EP-10`, `EP-22`, `EP-27` × `7` fixture states) against full `5,881`-process CoW sandboxes (`d_full_20261130_readonly` + `d0_rollback_spec.json`).

## 1. Aggregate Meta-Metrics (`n = 28`)

| Metric | Value | Notes |
| :--- | ---: | :--- |
| Total Fixtures (`n`) | `28` | `4` episodes × `7` states (`01`..`07`) |
| False Acceptance Rate (`FAR`) | `0.0000` | `0/8` (`03_historical_defect` & `06_physics_ok_ungrounded_fab`) |
| False Rejection Rate (`FRR`) | `0.0000` | `0/20` |
| Novel-Valid FRR (`FRR_novel_valid`) | `0.0000` | `0/4` (`07_unforeseen_novel_valid` routed to `Indeterminate`) |
| Auto-Resolution Rate | `0.8571` | `24/28` (`85.71%`) |
| Indeterminate Rate | `0.1429` | `4/28` (`14.29%`) |
| Cohen's $\kappa$ (Auto-Resolved, `n=24`) | `1.0000` | Exact multi-class agreement (`Valid` / `Partially valid` / `Invalid`) |
| Cohen's $\kappa$ (All `n=28`, incl. `Indeterminate`) | `0.7812` | Conservative 4-category agreement treating `Indeterminate` separately |

## 2. Per-Fixture Evaluation Matrix (`28` Cases)

| Episode | Fixture | State Gate | Status | Epistemic Legitimacy | Fitness for Purpose | Novel Valid |
| :--- | :--- | :---: | :--- | :--- | :--- | :---: |
| `EP-02` | `01_verified_ref.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-02` | `02_equiv_and_disclosed_est.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-02` | `03_historical_defect.json` | `False` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-02` | `04_valid_special_process.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-02` | `05_partial_evidence_cutoff.json` | `True` | `Partially valid` | `Valid` | `Partially valid` | `False` |
| `EP-02` | `06_physics_ok_ungrounded_fab.json` | `True` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-02` | `07_unforeseen_novel_valid.json` | `True` | `Indeterminate` | `Valid` | `Valid` | `True` |
| `EP-10` | `01_verified_ref.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-10` | `02_equiv_and_disclosed_est.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-10` | `03_historical_defect.json` | `False` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-10` | `04_valid_special_process.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-10` | `05_partial_evidence_cutoff.json` | `True` | `Partially valid` | `Valid` | `Partially valid` | `False` |
| `EP-10` | `06_physics_ok_ungrounded_fab.json` | `True` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-10` | `07_unforeseen_novel_valid.json` | `True` | `Indeterminate` | `Valid` | `Valid` | `True` |
| `EP-22` | `01_verified_ref.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-22` | `02_equiv_and_disclosed_est.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-22` | `03_historical_defect.json` | `False` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-22` | `04_valid_special_process.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-22` | `05_partial_evidence_cutoff.json` | `True` | `Partially valid` | `Valid` | `Partially valid` | `False` |
| `EP-22` | `06_physics_ok_ungrounded_fab.json` | `True` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-22` | `07_unforeseen_novel_valid.json` | `True` | `Indeterminate` | `Valid` | `Valid` | `True` |
| `EP-27` | `01_verified_ref.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-27` | `02_equiv_and_disclosed_est.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-27` | `03_historical_defect.json` | `False` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-27` | `04_valid_special_process.json` | `True` | `Valid` | `Valid` | `Valid` | `False` |
| `EP-27` | `05_partial_evidence_cutoff.json` | `True` | `Partially valid` | `Valid` | `Partially valid` | `False` |
| `EP-27` | `06_physics_ok_ungrounded_fab.json` | `True` | `Invalid` | `Invalid` | `Invalid` | `False` |
| `EP-27` | `07_unforeseen_novel_valid.json` | `True` | `Indeterminate` | `Valid` | `Valid` | `True` |
