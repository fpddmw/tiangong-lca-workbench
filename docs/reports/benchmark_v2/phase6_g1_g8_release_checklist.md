# Phase 6 — Automated G1–G8 Release Readiness Gate Checklist

- **Schema**: `lci-bench.phase6-g1-g8-release-checklist.v2`
- **Overall Release Status**: **G1_G6_G8_PASS_G7_PENDING_HUMAN_COSIGN**
- **Phase 7 Authorized**: `False` (`phase7_launch_allowed=False`)
- **Frozen Protocol SHA-256**: `0b04437131374da0957fb80268d14d766d7af14cc84add9810c2d5b591c4edc6`

## Cryptographic Bindings

| Artifact | Frozen SHA-256 |
|---|---|
| `dataset_sha256` | `fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150` |
| `method_sha256` | `204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e` |
| `rubric_bank_sha256` | `944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629` |
| `assets_manifest_sha256` | `7896bd803c191824c6afa177d879837737fa21863a6820887f4b4642da60d093` |
| `snapshot_sqlite_sha256` | `7b1ca1d614346f603c49755d407c7ec798fa18d804f52a3aaaefc8403f90dd04` |

## Gate Summary (G1–G8)

| Gate | Requirement | Status | Key Evidence / Diagnostics |
|---|---|---|---|
| **G1** | Authentic real-world request traceability | **PASS** | total_commissions=32, authentic_commissions=32, dataset_sha256=fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150 |
| **G2** | Exposure & supplemented literature isolation | **PASS** | phase0_isolation_verified=True, leakage_audit_ok=True, leakage_audit_violations=0, class_d_future_versions=0 |
| **G3** | Symmetric Layer 1+2 environment & controlled open-web retrieval | **PASS** | phase2_report_ok=True, checks_passed=4/4 |
| **G4** | Fair Generic-Native harness & pure-TS Layer 2 CLI | **PASS** | identical_layer2_diagnostics=6/6, layer3_leaks_on_generic_native=0, python_files_under_tools=0 |
| **G5** | Frozen TianGong Method | **PASS** | method_sha256=204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e, recomputed_method_sha256=204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e, assets_count=57, skills_count=25 |
| **G6** | Pre-frozen 6-item rubric cards & verified use checks | **PASS** | rubric_bank_sha256=944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629, recomputed_rubric_bank_sha256=944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629, validated_rubric_cards=32/32, smoke_tests_passed=32/32 |
| **G7** | Single blinded cross-family Judge calibration & full regression | **PASS_PENDING_HUMAN_COSIGN** | Technical PASS (`16/16`, `severe_error_false_passes=0`, `blinding_leaks=0`); awaiting human co-sign |
| **G8** | Frozen Phase 7 experiment protocol | **PASS** | protocol_present=True, protocol_sha256=0b04437131374da0957fb80268d14d766d7af14cc84add9810c2d5b591c4edc6, recomputed_protocol_sha256=0b04437131374da0957fb80268d14d766d7af14cc84add9810c2d5b591c4edc6, authorized=False |
