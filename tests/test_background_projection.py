import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import audit_hygiene
import background_projection as bp
import cross_product as cp
import dsh_trace
import foreground_audit as fa
import production_release as pr
import project
import trace as trace_mod


def _write(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(obj, str):
        path.write_text(obj, encoding="utf-8")
    else:
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _make_run(run_dir: Path, *, proc_uid: str, proc_ver: str, b_coeff: float, x_val: float, cf: float, cutoff_amt: float | None = None):
    flow_uid = "fe0acd60-3ddc-11dd-a6fc-0050c2490048"
    flow_ver = "04.00.004"
    mid_flow = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    cut_flow = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    exchanges_root = [
        {"id": "0", "flow": {"id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "version": "01.01.000"}, "direction": "Output", "amount": 1.0, "kind": "Product flow", "unit": "unit"},
        {"id": "1", "flow": {"id": mid_flow, "version": "01.00.000"}, "direction": "Input", "amount": x_val, "kind": "Product flow", "unit": "MJ"},
    ]
    cutoffs = []
    if cutoff_amt is not None:
        exchanges_root.append(
            {"id": "2", "flow": {"id": cut_flow, "version": "01.01.000"}, "direction": "Input", "amount": cutoff_amt, "kind": "Product flow", "unit": "kg"}
        )
        cutoffs.append({"port": {"instanceId": "1", "exchangeId": "2"}, "reason": "Missing upstream supplier"})

    prepared = {
        "schemaVersion": "lca.model-prepared.v1",
        "modelHash": "mhash123",
        "model": {
            "reference": {"instanceId": "1", "exchangeId": "0"},
            "instances": [
                {
                    "id": "1",
                    "process": {"id": "11111111-1111-4111-8111-111111111111", "version": "01.01.000"},
                    "referenceExchangeId": "0",
                    "exchanges": exchanges_root,
                },
                {
                    "id": "2",
                    "process": {"id": proc_uid, "version": proc_ver},
                    "referenceExchangeId": "0",
                    "exchanges": [
                        {"id": "0", "flow": {"id": mid_flow, "version": "01.00.000"}, "direction": "Output", "amount": 1.0, "kind": "Product flow", "unit": "MJ"},
                    ],
                },
            ],
            "connections": [
                {"supplier": {"instanceId": "2", "exchangeId": "0"}, "consumer": {"instanceId": "1", "exchangeId": "1"}}
            ],
            "cutoffs": cutoffs,
        },
        "numeric": {
            "reference": {"flow": {"id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "version": "01.01.000"}, "unit": "unit"},
            "views": [
                {"port": {"instanceId": "1", "exchangeId": "0"}, "flow": {"id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc", "version": "01.01.000"}, "unit": "unit", "pivot": 1.0},
                {"port": {"instanceId": "2", "exchangeId": "0"}, "flow": {"id": mid_flow, "version": "01.00.000"}, "unit": "MJ", "pivot": 1.0},
            ],
            "y": [1.0, 0.0],
            "inventoryAxes": [
                {"flow": {"id": flow_uid, "version": flow_ver}, "direction": "Input", "unit": "MJ"}
            ],
            "methodAxes": [
                {"id": "b2ad6110-c78d-11e6-9d9d-cec0c932ce01", "version": "01.00.000", "unit": "MJ"}
            ],
            "b": [[0.0, b_coeff]],
            "c": [[cf]],
        },
    }
    prep_path = _write(run_dir / "prepared.json", prepared)
    prep_sha = hashlib.sha256(prep_path.read_bytes()).hexdigest()
    h_val = x_val * b_coeff * cf
    result = {
        "preparedArtifactSha256": prep_sha,
        "modelHash": "mhash123",
        "x": [1.0, x_val],
        "g": [x_val * b_coeff],
        "h": [h_val],
        "completeLciaScores": True,
    }
    _write(run_dir / "result.json", result)
    _write(run_dir / "lcia_25.json", {
        "items": [{"id": "b2ad6110-c78d-11e6-9d9d-cec0c932ce01", "version": "01.00.000", "unit": "MJ", "amount": h_val, "name": "Resource use, fossils"}]
    })
    return flow_uid, flow_ver


class V33DiagnosticsAndHandoffTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)

    def test_background_projection_detects_raw_vs_published_and_skips_version_mismatch(self):
        proc_uid, proc_ver = "084016c6-1391-417c-9443-a2f340bfc1d2", "01.00.001"
        run_dir = self.root / "run_active"
        flow_uid, flow_ver = _make_run(run_dir, proc_uid=proc_uid, proc_ver=proc_ver, b_coeff=3.81894e-5, x_val=1000.0, cf=1.0, cutoff_amt=12.5)
        raw_proc = _write(self.root / "raw.json", {
            "processDataSet": {
                "processInformation": {
                    "dataSetInformation": {"common:UUID": proc_uid, "name": {"baseName": {"@xml:lang": "en", "#text": "Grid electricity"}}},
                    "quantitativeReference": {"referenceToReferenceFlow": "0"},
                    "time": {"common:referenceYear": 2023},
                    "geography": {"locationOfOperationSupplyOrProduction": {"@location": "CN"}},
                },
                "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": proc_ver}},
                "exchanges": {"exchange": [
                    {"@dataSetInternalID": "0", "exchangeDirection": "Output", "resultingAmount": "3.6", "quantitativeReference": True,
                     "referenceToFlowDataSet": {"@refObjectId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "@version": "01.00.000"}},
                    {"@dataSetInternalID": "1", "exchangeDirection": "Input", "resultingAmount": "5.544519757",
                     "referenceToFlowDataSet": {"@refObjectId": flow_uid, "@version": flow_ver, "common:shortDescription": {"@xml:lang": "en", "#text": "hard coal"}}},
                ]},
            }
        })
        pub_lci = _write(self.root / "pub_lci.json", {
            "source": {"id": proc_uid, "version": proc_ver},
            "publication": {"releaseVersion": "2026.11.1"},
            "data": {
                "nonzeroCount": 1,
                "items": [{"key": {"flowId": flow_uid, "flowVersion": flow_ver, "direction": "Input", "unit": {"name": "MJ"}}, "name": "hard coal", "amount": 3.81894e-5}],
            },
        })
        out = bp.analyze_background(process_path=raw_proc, lci_path=pub_lci, run_dirs=[run_dir])
        self.assertTrue(out["identity"]["comparable_raw_vs_published"])
        self.assertEqual(len(out["raw_vs_published"]), 1)
        self.assertAlmostEqual(out["raw_vs_published"][0]["raw_per_ref_unit"], 5.544519757 / 3.6, places=6)
        col = out["runs"][0]["matched_columns"][0]
        self.assertTrue(col["is_active"])
        sens = col["conditional_sensitivities"][0]["affected_methods"][0]
        expected_delta = 1000.0 * (5.544519757 / 3.6 - 3.81894e-5) * 1.0
        self.assertAlmostEqual(sens["delta_h_if_raw_direct"], expected_delta, places=4)

        # Negative counterexample: zero-activity column must NOT emit conditional sensitivity
        run_zero = self.root / "run_zero"
        _make_run(run_zero, proc_uid=proc_uid, proc_ver=proc_ver, b_coeff=3.81894e-5, x_val=0.0, cf=1.0)
        out_zero = bp.analyze_background(process_path=raw_proc, lci_path=pub_lci, run_dirs=[run_zero])
        self.assertFalse(out_zero["runs"][0]["matched_columns"][0]["is_active"])
        self.assertEqual(out_zero["runs"][0]["matched_columns"][0]["conditional_sensitivities"], [])

        # Negative counterexample: version mismatch stops direct raw-vs-published comparison
        pub_wrong_ver = _write(self.root / "pub_wrong.json", {
            "source": {"id": proc_uid, "version": "02.00.000"},
            "data": {"items": []},
        })
        out_mis = bp.analyze_background(process_path=raw_proc, lci_path=pub_wrong_ver)
        self.assertFalse(out_mis["identity"]["comparable_raw_vs_published"])
        self.assertEqual(out_mis["identity"]["warnings"][0]["code"], "process_version_mismatch")

    def test_cross_product_unlinked_exposure_and_reconstructability_audit(self):
        run_a = self.root / "proj/runs/main/work/m_a"
        _make_run(run_a, proc_uid="084016c6-1391-417c-9443-a2f340bfc1d2", proc_ver="01.00.001", b_coeff=0.1, x_val=2.0, cf=1.0, cutoff_amt=12.5)
        cross = cp.analyze_cross_product([{"directory": str(run_a), "product": "P1"}])
        uexp = cross["unlinked_exposure"]
        self.assertEqual(len(uexp["direct"]), 1)
        self.assertEqual(uexp["direct"][0]["statuses"], ["missing_supplier_cutoff"])
        self.assertAlmostEqual(uexp["direct"][0]["amount_per_demand"][str(run_a)], 12.5, places=6)

        # Pre-aggregation reconstructability observations (/tmp dep + unresolved provenance)
        _write(self.root / "proj/runs/main/work/scripts/agg.py", 'CACHE = "/tmp/lca/cache.json"\n')
        _write(self.root / "proj/runs/main/work/scripts/bg_provenance.json", {"unresolved_trace_flows_count": 7, "unresolved_trace_flows": [1, 2, 3, 4, 5, 6, 7]})
        plan = _write(self.root / "proj/plan.json", {
            "products": [{"id": "P1", "unit": "unit"}],
            "tasks": {"main": {"role": "active", "label": "s0", "products": ["P1"]}},
            "expected_models": [{"label": "s0", "directory": "runs/main/work/m_a", "product": "P1", "stage": "A1-A3", "scenario": "base", "role": "baseline"}],
        })
        aud = fa.run_audit(root=self.root / "proj", plan_path=plan)
        codes = {w["code"] for w in aud["warnings"]}
        self.assertIn("external_temp_script_dependency", codes)
        self.assertIn("pre_aggregation_unresolved_records", codes)
        self.assertEqual(aud["facts"]["reconstructability"]["pre_aggregation_unresolved"][0]["unresolved_count"], 7)

    def test_dsh_origin_session_transition_and_long_tail_preservation(self):
        # 1. Partial DSH stream allowed only when allow_partial=True
        sid1 = "session-11111111-1111-4111-8111-111111111111"
        sid2 = "session-22222222-2222-4222-8222-222222222222"
        partial_path = self.root / "partial.jsonl"
        with partial_path.open("w", encoding="utf-8") as f:
            reason = dsh_trace.record([json.dumps({"type": "session", "sessionId": sid1})], f, "hello", allow_partial=True)
        self.assertEqual(reason, "partial")
        pmeta, pevs = dsh_trace.load(partial_path, allow_partial=True)
        self.assertTrue(pmeta["partial"])
        self.assertEqual(pmeta["status"], "partial")

        # 2. Two-session handoff with --origin proxy + >16k text preserving trailing negation
        proj_root = self.root / "projects"
        proj_root.mkdir()
        p = proj_root / "ent"
        p.mkdir()
        (p / "trajectory").mkdir()
        project.write(p / "project.json", {"name": "ent", "created": "2026-12-27T00:00:00Z"})
        (p / "runs/main").mkdir(parents=True)
        project.write(p / "runs/main/task.json", {"task": "main", "title": "Main", "delivery": "candidate"})
        _write(p / "runs/main/report.md", "ok")

        long_tail_reply = ("A" * 17000) + "\nCRITICAL_TAIL_NEGATION: DO NOT USE OLD ALLOCATION."
        l1 = self.root / "l1.jsonl"
        with l1.open("w", encoding="utf-8") as f:
            dsh_trace.record(map(json.dumps, [
                {"type": "session", "sessionId": sid1},
                {"type": "final", "sessionId": sid1, "reason": {"kind": "completed"}, "text": long_tail_reply},
            ]), f, "Start turn 1")

        handoff_text = "Enterprise handoff: verify meter C before recomputing A and B."
        handoff_sha = hashlib.sha256(handoff_text.encode("utf-8")).hexdigest()
        l2 = self.root / "l2.jsonl"
        with l2.open("w", encoding="utf-8") as f:
            dsh_trace.record(map(json.dumps, [
                {"type": "session", "sessionId": sid2},
                {"type": "final", "sessionId": sid2, "reason": {"kind": "completed"}, "text": "Verified meter C and corrected predecessor."},
            ]), f, f"Verbatim handoff:\n{handoff_text}")

        class _Args:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        trace_mod.capture(p, _Args(
            label="s0", task=["main"], all_tasks=False, agent=[], auto_children=False, dsh_stream=[],
            host="dsh", role="main", origin="proxy", handoff_from=None, handoff_sha256=None,
            allow_partial=False, related_to=None, note="turn1", since=None, thread=None, stream=l1, link=None, prompt=None,
        ))
        trace_mod.capture(p, _Args(
            label="s1", task=["main"], all_tasks=False, agent=[], auto_children=False, dsh_stream=[],
            host="dsh", role="main", origin="proxy", handoff_from="s0", handoff_sha256=handoff_sha,
            allow_partial=False, related_to="s0", note="handoff successor", since=None, thread=None, stream=l2, link=None, prompt=None,
        ))

        m1 = trace_mod.verify(p, "s1")
        self.assertEqual(m1["session_transition"]["kind"], "handoff")
        self.assertEqual(m1["session_transition"]["handoff_sha256"], handoff_sha)

        # Normalize history events & check tail preservation + origin=proxy => human_in_the_loop=False
        evs0 = [json.loads(line) for line in (p / "trajectory/s0/events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        evs1 = [json.loads(line) for line in (p / "trajectory/s1/events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        norm_in0 = pr._normalize_history_event(evs0[1], version_str="v1", child_sessions=set(), fallback_at="", sanitize_fn=audit_hygiene.sanitize_text, anon_session="s1")
        self.assertEqual(norm_in0["actor"], "proxy")
        self.assertIs(norm_in0["human_in_the_loop"], False)
        self.assertEqual(norm_in0["session"], "s1")
        norm_res0 = pr._normalize_history_event(evs0[-1], version_str="v1", child_sessions=set(), fallback_at="", sanitize_fn=audit_hygiene.sanitize_text, anon_session="s1")
        self.assertTrue(norm_res0["truncated"])
        self.assertIn("CRITICAL_TAIL_NEGATION: DO NOT USE OLD ALLOCATION.", norm_res0["text"])
        norm_in1 = pr._normalize_history_event(evs1[1], version_str="v1", child_sessions=set(), fallback_at="", sanitize_fn=audit_hygiene.sanitize_text, anon_session="s2")
        self.assertEqual(norm_in1["session"], "s2")
        self.assertEqual(norm_in1["forwarded_from"], "s0")
        self.assertEqual(norm_in1["handoff_sha256"], handoff_sha)


if __name__ == "__main__":
    unittest.main()
