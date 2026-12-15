# Phase 6 — Comprehensive Leakage & Blinding Audit

- **Schema**: `lci-bench.phase6-leakage-and-blinding-audit.v2`
- **Overall Verdict**: **PASS** (`violation_count=0`)
- **Files Scanned**: `362`

## Audit Check Matrix

| Check | Status | Details |
|---|---|---|
| Zero Python files under `tools/` | PASS | `0` `.py` files |
| Personal path & secret & Feishu-URL hygiene | PASS | personal=`0`, secrets=`0`, feishu_urls=`0`, forbidden_tokens=`0` |
| 32/32 `public_goal.json` clean-intake gate | PASS | `32/32` passed `verify_author_workspace_clean()` |
| 32/32 stripped rubric blinding & hidden-key guard | PASS | `32/32` clean (`blinding_leaks=0`, `hidden_key_leaks=0`) |
| Zero quarantine / prior-nomination / CASE / Set A+B overlap | PASS | `0` overlaps across `50` formal+reserve commissions |
| Zero future versions in Class D | PASS | `0` future versions across `8/8` Class D commissions |
| Host-only rubric schema & asset manifest integrity | PASS | `asset_count=57`, `rubric_schema_excluded=True`, `ef31_excluded=True`, `guardrail_purification=True` |

## Transparent Host-Side Security Spec / TS Guard Mentions (Non-Leaks)

The following host-side architecture specifications and TypeScript denylist guards explicitly name blocked directories/files as part of security enforcement (zero payloads or workspace mounts exposed):

- `runs/benchmark_v2/phase2/evidence_sealing_contract.json` (`host_control_dir_marker` — host_security_spec_or_ts_guard_denylist)
- `runs/benchmark_v2/phase2/network_policy.md` (`host_control_dir_marker` — host_security_spec_or_ts_guard_denylist)
- `runs/benchmark_v2/phase3/technical_diff_and_exclusions.md` (`ef31_protected_index_marker` — host_security_spec_or_ts_guard_denylist)
- `tools/ts/src/closure.ts` (`host_control_dir_marker` — host_security_spec_or_ts_guard_denylist)
- `tools/ts/src/closure.ts` (`private_eval_zone_marker` — host_security_spec_or_ts_guard_denylist)
- `tools/ts/src/guardrails.ts` (`ef31_protected_index_marker` — host_security_spec_or_ts_guard_denylist)
- `tools/ts/src/lca-cow.ts` (`host_control_dir_marker` — host_security_spec_or_ts_guard_denylist)
- `tools/ts/src/lca-cow.ts` (`private_eval_zone_marker` — host_security_spec_or_ts_guard_denylist)

## Violations Detected

None (`0` violations).
