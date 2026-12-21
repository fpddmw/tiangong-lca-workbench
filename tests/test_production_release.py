import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import production_release as rel


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = p = Path(tmp.name)
        for d in ("runs/x/work", "trajectory/a", "trajectory/_files"):
            (p / d).mkdir(parents=True)
        m = {
            "label": "a",
            "count": 0,
            "tasks": ["x"],
            "events_sha256": hashlib.sha256(b"").hexdigest(),
            "children": [],
            "files": {},
        }
        (p / "trajectory/a/events.jsonl").write_bytes(b"")
        for k in ("prepared", "result", "lcia_25"):
            path = "runs/x/work/" + k + ".json"
            raw = json.dumps([k]).encode()
            h = hashlib.sha256(raw).hexdigest()
            (p / path).write_bytes(raw)
            (p / "trajectory/_files" / h).write_bytes(raw)
            m["files"][path] = h
        (p / "trajectory/a/manifest.json").write_text(json.dumps(m))
        (p / "report.md").write_text("synthetic record")
        self.plan = dict(
            tasks=dict(
                x=dict(
                    role="active",
                    reason="first",
                    products=["p"],
                    depends_on=[],
                    label="a",
                )
            ),
            products=[dict(id="p")],
            scope="factory",
            timeline=["a"],
            supplements=["report.md"],
        )

    def test_register_verified_release(self):
        p = self.p / "projects" / "synthetic"
        p.mkdir(parents=True)
        for name in ("runs", "trajectory", "report.md"):
            (self.p / name).rename(p / name)
        self.plan["aliases"] = ["合成板材厂", "合成板材厂"]
        h = rel.freeze(p, "v1", self.plan)
        receipt = p.parent / ".release-index/synthetic/v1.json"
        with self.assertRaises(ValueError):
            rel.verify_and_register(p, "v1", "0" * 64)
        self.assertFalse(receipt.exists())
        self.assertEqual(rel.verify_and_register(p, "v1", h, ["板材厂"]), h)
        saved = receipt.read_bytes()
        self.assertEqual(
            rel.read(receipt),
            dict(
                schema="lca-handoff/1",
                project="synthetic",
                version="v1",
                aliases=["合成板材厂", "板材厂"],
                sha256=h,
            ),
        )
        self.assertEqual(rel.verify_and_register(p, "v1", h), h)
        with self.assertRaises(ValueError):
            rel.verify_and_register(p, "v1", h, ["其他名称"])
        self.assertEqual(saved, receipt.read_bytes())

    def test_invalid_alias(self):
        for bad in ("bad", [" "], ["a/b"], ["a\\b"], [None], ["x\ny"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rel.assemble(self.p, {**self.plan, "aliases": bad})

    def test_absent_directory_survives_seal(self):
        self.plan["expected_models"] = [
            dict(
                label="a",
                directory="runs/x/work/absent",
                product="p",
                stage="stage-two",
                scenario="base",
            )
        ]
        h = rel.freeze(self.p, "v2", self.plan)
        self.assertEqual(rel.verify(self.p, "v2", h), h)
        warnings = rel.read(self.p / "releases/v2/delivery.json")["warnings"]
        self.assertEqual(warnings[0]["missing"], ["model_directory_or_prepared"])
        with self.assertRaises(ValueError):
            rel.assemble(
                self.p,
                {**self.plan, "expected_models": self.plan["expected_models"] * 2},
            )

    def test_product_without_explicit_model_manifest(self):
        self.assertEqual(
            rel.model_gaps(self.plan, []), [dict(product="p", missing=["native_model"])]
        )
        self.assertEqual(
            rel.model_gaps(
                self.plan,
                [dict(label="a", directory="p1", products=["p", "q"], missing=[])],
            ),
            [dict(product="p", missing=["product_mapping"])],
        )

    def test_seal(self):
        sha = rel.freeze(self.p, "v1", self.plan)
        self.assertEqual(rel.verify(self.p, "v1", sha), sha)
        self.assertEqual(
            rel.read(self.p / "releases/v1/models.json")[0]["layout"], "flat"
        )
        with self.assertRaises(ValueError):
            rel.freeze(self.p, "v1", self.plan)
        (self.p / "report.md").write_text("later change")
        self.assertEqual(rel.verify(self.p, "v1", sha), sha)
        (self.p / "releases/v1/supplements/report.md").write_text("changed")
        with self.assertRaises(ValueError):
            rel.verify(self.p, "v1", sha)

    def test_unarchived(self):
        (self.p / "runs/y").mkdir()
        self.assertEqual(rel.inventory(self.p)["unarchived"], ["y"])
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)

    def test_mutations(self):
        (self.p / "runs/x/work/result.json").write_text("{}")
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)
        self.plan["tasks"]["x"]["historical_basis"] = "selecting earlier delivery"
        sha = rel.freeze(self.p, "old", self.plan)
        next((self.p / "trajectory/_files").iterdir()).write_text("oops")
        with self.assertRaises(ValueError):
            rel.verify(self.p, "old", sha)

    def test_graph_and_bad_supplement(self):
        self.plan["tasks"]["x"]["depends_on"] = ["missing"]
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)
        self.plan["tasks"]["x"]["depends_on"] = []
        self.plan["supplements"] = ["session.json"]
        with self.assertRaises(ValueError):
            rel.assemble(self.p, self.plan)
