"""Operator staging contracts. No production materials, network or model calls."""
from argparse import Namespace
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments.pcf import intake_copy, stage as pcf


class PcfExperimentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        source = self.base / "enterprise"
        (source / "evidence").mkdir(parents=True)
        (source / "catalog.csv").write_text("product_id,name\na,A\nb,B\n")
        (source / "enterprise-context.yaml").write_text(json.dumps(dict(enterprise_id="sample")))
        (source / "evidence/shared-evidence-index.yaml").write_text("items: []\n")
        (source / "old-evaluation.txt").write_text("prior-only")
        ref = self.base / "reference"
        (ref / "scripts").mkdir(parents=True)
        for name in ("doctor", "validate_workspace"):
            (ref / "scripts" / (name + ".py")).write_text("print('synthetic check')\n")
        self.args = Namespace(out=self.base / "batch", design="production", reference=ref, company="Sample",
                              materials=source, cutoff=date(2026, 12, 27), enterprise="sample")
        tools = dict(cli="test", tiangong_ai="test", solver=dict(ready=True))
        for mocker in (patch.object(pcf, "RUNTIME", pcf.fingerprint(pcf.inventory(ref))),
                       patch.object(pcf, "host_snapshot", return_value=dict(tools=tools, pcr=None)),
                       patch.object(pcf.pr, "probe_tools", return_value=tools)):
            mocker.start()
            self.addCleanup(mocker.stop)

    def test_one_brief_but_distinct_methods_and_no_prior_outputs(self):
        batch = pcf.stage(self.args)
        self.assertEqual(len(batch["runs"]), 6)
        self.assertEqual(batch["product_ids"], ["a", "b"])
        self.assertEqual(set(batch["materials"]), set(pcf.FILES))
        prompts = set()
        for mid, slot in batch["runs"].items():
            run = self.args.out / slot["run"]
            work = run / "work"
            self.assertNotIn("old-evaluation.txt", [p.name for p in work.rglob("*")])
            self.assertEqual(pcf.digest(work / "task.md"), batch["source"]["task.md"])
            if mid == pcf.REFERENCE:
                self.assertEqual(sorted(p.stem for p in (run / "record/products").iterdir()), ["a", "b"])
            else:
                prompts.add((run / "record/initial.txt").read_bytes())
                info = json.loads((run / "record/run.json").read_text())["info_boundary"]
                self.assertEqual(info["continuation_mode"], "multi-turn")
        self.assertEqual(len(prompts), 1)
        origin = self.args.out / batch["runs"]["generic-native"]["run"]
        self.assertFalse((origin / "work/AGENTS.md").exists())
        prior = origin / "delivery/old.json"
        prior.write_text("{}")
        with self.assertRaisesRegex(ValueError, "already used"):
            pcf.verify(self.args.out)
        prior.unlink()
        (origin / "work/inputs/catalog.csv").write_text("altered")
        with self.assertRaisesRegex(ValueError, "changed"):
            pcf.verify(self.args.out)
        pcf.verify(self.args.out, "lciminer")
        with self.assertRaisesRegex(ValueError, "exists"):
            pcf.stage(self.args)

    def test_discovery_has_no_catalog(self):
        self.args.design = "discovery"
        with self.assertRaisesRegex(ValueError, "Discovery"):
            pcf.stage(self.args)
        self.assertFalse(self.args.out.exists())
        self.args.materials = None
        batch = pcf.stage(self.args)
        self.assertEqual(set(batch["runs"]), {pcf.REFERENCE, "generic-native"})
        self.assertEqual(batch["materials"], {})
        self.assertFalse(list(self.args.out.rglob("catalog.csv")))

    def test_no_silent_admission_of_prior_states_duplicates_or_links(self):
        source = self.args.materials
        for invalid in ("product_id,status\na,completed\n", "product_id,status,delivery_status\na,pending,completed\n",
                        "product_id\na\nA\n", "product_id\n../bad\n"):
            (source / "catalog.csv").write_text(invalid)
            with self.assertRaises(ValueError):
                pcf.stage(self.args)
        (source / "catalog.csv").unlink()
        (source / "catalog.csv").symlink_to(source / "old-evaluation.txt")
        with self.assertRaisesRegex(ValueError, "Linked"):
            pcf.stage(self.args)

    def test_unverified_reference_is_not_executed(self):
        probe = self.args.reference / "scripts/doctor.py"
        probe.write_text("raise SystemExit(42)\n")
        with self.assertRaisesRegex(ValueError, "Expected verified production files"):
            pcf.stage(self.args)
        self.assertFalse(self.args.out.exists())

    def test_other_enterprise_or_post_cutoff_context_rejected(self):
        self.args.enterprise = "different"
        with self.assertRaisesRegex(ValueError, "Wrong enterprise"):
            pcf.stage(self.args)
        self.args.enterprise = "sample"
        context = self.args.materials / "enterprise-context.yaml"
        context.write_text(json.dumps(dict(enterprise_id="sample", cutoff_date="2027-01-01")))
        with self.assertRaisesRegex(ValueError, "newer"):
            pcf.stage(self.args)


class NativeIntakeCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw, self.out = Path(tmp.name) / "native", Path(tmp.name) / "handoff"
        self.model = "models/part-a/calc_lcia.json"
        path = self.raw / self.model
        path.parent.mkdir(parents=True)
        path.write_text('{"outputDirectory":"/Users/synthetic/source","amount":1.234567890123456789}')
        path.chmod(0o400)
        (path.parent / "prepared.json").write_text("{}")
        self.files = {rel: dict(exported_sha256=h, bytes=(self.raw / rel).stat().st_size)
                      for rel, h in pcf.inventory(self.raw).items()}
        pcf.save(self.raw / "export-summary.json", dict(schema_version=1, layout="intake", files=self.files))
        pcf.save(self.raw / "manifest.json", dict(indicators=["GWP100"]))

    def test_only_replace_output_field_and_keep_receipt_outside(self):
        before = pcf.inventory(self.raw)
        receipt = intake_copy.make_copy(self.raw, self.out)
        self.assertEqual(before, pcf.inventory(self.raw))
        self.assertEqual(receipt["original"], before)
        self.assertEqual(receipt["normalized"], {self.model: "outputDirectory"})
        self.assertEqual(receipt["package"], pcf.inventory(self.out / "package"))
        self.assertEqual((self.out / "package" / self.model).read_text(),
                         '{"outputDirectory":"models/part-a","amount":1.234567890123456789}')
        self.assertTrue(receipt["hygiene"]["ok"])
        self.assertFalse((self.out / "package/export-summary.json").exists())
        with self.assertRaises(ValueError):
            intake_copy.make_copy(self.raw, self.out)

    def test_reject_drift_and_never_edit_unrelated_paths(self):
        with self.assertRaises(ValueError):
            intake_copy.make_copy(self.raw, self.raw / "copy")
        (self.raw / "models/part-a/prepared.json").write_text('{"modified":true}')
        with self.assertRaisesRegex(ValueError, "hash or size"):
            intake_copy.make_copy(self.raw, self.out)
        (self.raw / "models/part-a/prepared.json").write_text("{}")
        pcf.save(self.raw / "manifest.json", dict(extra="/Users/synthetic/source"))
        with self.assertRaisesRegex(ValueError, "local_path"):
            intake_copy.make_copy(self.raw, self.out)
        self.assertFalse(self.out.exists())
