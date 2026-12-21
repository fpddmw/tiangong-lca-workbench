import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import production_release as rel
from production_audit import background, inspect

BIN = Path(__file__).resolve().parents[1] / "bin"


def raw(d):
    return json.dumps(d).encode()


class ProductionCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / "runs/one/work/base"
        self.run_dir.mkdir(parents=True)
        ref = dict(id="mass", version="1")
        port = dict(instanceId="1", exchangeId="1")
        self.prepared = dict(
            modelHash="abc",
            model=dict(
                reference=port,
                instances=[
                    dict(
                        id="1",
                        process=ref,
                        exchanges=[
                            dict(id="1", unit="kg", flow=ref, direction="Output"),
                            dict(id="2", unit="kg", flow=ref, direction="Output"),
                        ],
                    )
                ],
                connections=[],
                cutoffs=[dict(port=dict(instanceId="1", exchangeId="2"))],
            ),
            numeric=dict(
                a=[[0]],
                b=[[1]],
                c=[[5e-11], [0]],
                views=[dict(port=port)],
                reference=dict(unit="kg", flow=ref),
                inventoryAxes=["air"],
                methodAxes=[dict(id=s, unit="u", version="1") for s in ("m", "n")],
                y=[1],
            ),
        )
        self.result = dict(
            modelHash="abc",
            preparedArtifactSha256=hashlib.sha256(raw(self.prepared)).hexdigest(),
            completeLciaScores=True,
            x=[1],
            g=[1],
            h=[5e-11, 0],
        )
        self.items = [
            dict(**axis, amount=v)
            for axis, v in zip(self.prepared["numeric"]["methodAxes"], self.result["h"])
        ]
        self.ledger = dict(
            m=dict(
                unit="u",
                version="1",
                amount=7e-11,
                terms=[dict(id="one", port="1/2", amount=2e-11)],
            ),
            n=dict(unit="u", version="1", amount=0),
        )
        for path, value in self.files().items():
            (self.run_dir / path).write_bytes(value)

    def files(self):
        return dict(
            zip(
                ("prepared.json", "result.json", "lcia_25.json"),
                map(raw, (self.prepared, self.result, self.items)),
            )
        )

    def review(self):
        return inspect(self.files().__getitem__, "flat", self.ledger)

    def test_numbers(self):
        self.assertEqual(self.review()["review"]["zeros"], ["n"])
        self.assertEqual(self.review()["review"]["unmapped_cutoffs"]["m"], [])
        self.items[0]["amount"] = 0
        with self.assertRaisesRegex(ValueError, "LCIA"):
            self.review()

    def test_adjustments(self):
        term = self.ledger["m"]["terms"][0]
        term["port"] = "1/8"
        with self.assertRaisesRegex(ValueError, "unknown cutoff"):
            self.review()
        term["port"] = "1/2"
        self.ledger["m"]["terms"].append(term)
        with self.assertRaisesRegex(ValueError, "repeated"):
            self.review()
        self.ledger["m"]["terms"] = []
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.review()

    def test_binding_and_residual(self):
        self.result["h"][0] = 0
        with self.assertRaisesRegex(ValueError, "equation c"):
            self.review()
        self.result["preparedArtifactSha256"] = "invalid"
        with self.assertRaisesRegex(ValueError, "binding"):
            self.review()

    def test_legacy_cli_and_all_cases(self):
        p = subprocess.run(
            [sys.executable, BIN / "lca_checks.py", self.root / "gone", self.run_dir],
            capture_output=True,
        )
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["checked"], 1)
        self.assertTrue(json.loads(p.stdout)["failures"])

    def test_background_pair(self):
        paths = []
        for i, v in enumerate([2, 2000, 0]):
            path = self.root / f"bg{i}.json"
            base = dict(
                complete=True, source=dict(id=str(i), version="1"), publication="v1"
            )
            result = dict(
                quantitativeReference=dict(
                    direction="Output", value=2, unit=dict(name="kg")
                )
            )
            path.write_bytes(
                raw(
                    dict(
                        **base,
                        data=dict(
                            result=result,
                            impacts=[
                                dict(
                                    method=dict(id="m", version="1", unit="u"), amount=v
                                )
                            ],
                        ),
                    )
                )
            )
            paths.append(path)
        inv = self.root / "lci.json"
        flow = dict(key=dict(direction="Input", flowName="Water"), amount=7)
        inv.write_bytes(
            raw(dict(**base, data=dict(result=result, items=[flow], nonzeroCount=1)))
        )
        values = background(paths, [inv])
        self.assertEqual(values["comparisons"][0]["magnitude_ratio"], 1000)
        self.assertEqual(values["comparisons"][0]["zeros"], ["2@1"])
        self.assertEqual(
            values["backgrounds"][2]["inventory"]["water_candidates"][0]["per_unit"],
            3.5,
        )
        inv.write_bytes(inv.read_bytes().replace(b"v1", b"v2"))
        with self.assertRaisesRegex(ValueError, "publication"):
            background(paths, [inv])

    def test_freeze_integrity(self):
        from production_audit import table

        d = self.run_dir
        (d / "values.json").write_bytes(raw(self.ledger))
        key = d.relative_to(self.root).as_posix()
        row = dict(
            label="s",
            product="A",
            directory=key,
            stage="plant",
            role="baseline",
            scenario="main",
            values=key + "/values.json",
        )
        plan = dict(
            release=dict(
                project=self.root.name,
                version="v1",
                owner="lead",
                table=dict(path=key + "/table.md", label="s"),
            ),
            timeline=["s"],
            scope="fixture",
            products=[{"id": "A"}],
            tasks=dict(
                one=dict(
                    role="active", label="s", reason="x", products=["A"], depends_on=[]
                )
            ),
            expected_models=[row],
        )
        (d / "table.md").write_text(table({key: {**self.review(), **row}}))
        arc = self.root / "trajectory"
        (arc / "_files").mkdir(parents=True)
        (arc / "s").mkdir()
        (arc / "s/events.jsonl").write_bytes(b"")

        def snapshot():
            files = {}
            for f in d.iterdir():
                h = hashlib.sha256(f.read_bytes()).hexdigest()
                files[key + "/" + f.name] = h
                (arc / "_files" / h).write_bytes(f.read_bytes())
            (arc / "s/manifest.json").write_bytes(
                raw(
                    dict(
                        label="s",
                        count=0,
                        tasks=["one"],
                        files=files,
                        children=[],
                        events_sha256=hashlib.sha256(b"").hexdigest(),
                    )
                )
            )

        snapshot()
        with self.assertRaisesRegex(ValueError, "version"):
            rel.freeze(self.root, "v2", plan)
        with self.assertRaisesRegex(ValueError, "project"):
            rel.freeze(
                self.root,
                "v1",
                {**plan, "release": {**plan["release"], "project": "other"}},
            )
        self.assertFalse(rel.assemble(self.root, plan)["warnings"])
        (d / "table.md").write_text("incorrect table")
        snapshot()
        with self.assertRaisesRegex(ValueError, "table differs"):
            rel.freeze(self.root, "v1", plan)
        plan["release"].pop("table")
        (d / "prepared.json").unlink()
        snapshot()
        with self.assertRaisesRegex(ValueError, "unexplained"):
            rel.freeze(self.root, "v1", plan)
