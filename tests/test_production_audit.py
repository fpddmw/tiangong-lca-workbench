import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import production_release as rel
from production_audit import background, inspect

BIN = Path(__file__).resolve().parents[1] / "infra/bin"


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
        ev_line = json.dumps(
            {"at": "2026-12-21T00:00:00Z", "event": "user", "text": "fixture"}
        ).encode("utf-8") + b"\n"
        (arc / "s/events.jsonl").write_bytes(ev_line)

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
                        coverage="visible-events",
                        count=1,
                        tasks=["one"],
                        files=files,
                        children=[],
                        events_sha256=hashlib.sha256(ev_line).hexdigest(),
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

    def test_freeze_integrity_preserves_method_name_in_table(self):
        from production_audit import table

        proj = self.root / "named_proj"
        d = proj / "runs/one/work/base"
        d.mkdir(parents=True)
        ref = dict(id="mass", version="1")
        port = dict(instanceId="1", exchangeId="1")
        named_axis = dict(
            id="climate_named",
            unit="kg CO2e",
            version="1",
            name=[{"@xml:lang": "en", "#text": "Climate change"}],
        )
        prepared = dict(
            modelHash="named_abc",
            model=dict(
                reference=port,
                instances=[
                    dict(
                        id="1",
                        process=ref,
                        exchanges=[
                            dict(id="1", unit="kg", flow=ref, direction="Output"),
                        ],
                    )
                ],
                connections=[],
                cutoffs=[],
            ),
            numeric=dict(
                a=[[0]],
                b=[[1]],
                c=[[2.5]],
                views=[dict(port=port)],
                reference=dict(unit="kg", flow=ref),
                inventoryAxes=["air"],
                methodAxes=[named_axis],
                y=[1],
            ),
        )
        prep_bytes = raw(prepared)
        result = dict(
            modelHash="named_abc",
            preparedArtifactSha256=hashlib.sha256(prep_bytes).hexdigest(),
            completeLciaScores=True,
            x=[1],
            g=[1],
            h=[2.5],
        )
        items = [dict(**named_axis, amount=2.5)]
        ledger = dict(climate_named=dict(unit="kg CO2e", version="1", amount=2.5))
        file_map = {
            "prepared.json": prep_bytes,
            "result.json": raw(result),
            "lcia_25.json": raw(items),
            "values.json": raw(ledger),
        }
        for fname, content in file_map.items():
            (d / fname).write_bytes(content)

        key = d.relative_to(proj).as_posix()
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
                project=proj.name,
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
        inspected = inspect(file_map.__getitem__, "flat", ledger, method_names={})
        table_text = table({key: {**inspected, **row}})
        self.assertIn("Climate change", table_text)
        (d / "table.md").write_text(table_text, encoding="utf-8")

        arc = proj / "trajectory"
        (arc / "_files").mkdir(parents=True)
        (arc / "s").mkdir()
        ev_line = json.dumps(
            {"at": "2026-12-21T00:00:00Z", "event": "user", "text": "fixture"}
        ).encode("utf-8") + b"\n"
        (arc / "s/events.jsonl").write_bytes(ev_line)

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
                        coverage="visible-events",
                        count=1,
                        tasks=["one"],
                        files=files,
                        children=[],
                        events_sha256=hashlib.sha256(ev_line).hexdigest(),
                    )
                )
            )

        snapshot()
        self.assertFalse(rel.assemble(proj, plan)["warnings"])
        sha = rel.freeze(proj, "v1", plan)
        self.assertEqual(rel.verify(proj, "v1", sha), sha)

        # Tampering ONLY the method Name column (numbers untouched) must be rejected.
        (d / "table.md").write_text(
            table_text.replace("Climate change", "Tampered method name"),
            encoding="utf-8",
        )
        snapshot()
        with self.assertRaisesRegex(ValueError, "table differs"):
            rel.freeze(proj, "v2", {**plan, "release": {**plan["release"], "version": "v2"}})

    def test_hygiene_scan_catches_leaks_and_passes_clean_dir(self):
        from production_audit import hygiene_scan

        clean = self.root / "clean_pkg"
        (clean / "history").mkdir(parents=True)
        (clean / "notes.md").write_text("Clean note with placeholder api_key=[redacted]\n", encoding="utf-8")
        (clean / "history/events.jsonl").write_text(
            json.dumps({"at": "2026-12-21T00:00:00Z", "actor": "user", "kind": "user", "text": "clean"}) + "\n",
            encoding="utf-8",
        )
        res = hygiene_scan(clean)
        self.assertTrue(res["ok"])
        self.assertEqual(res["violations"], [])

        # CLI --hygiene passes on clean dir
        p_ok = subprocess.run(
            [sys.executable, BIN / "production_audit.py", "--hygiene", str(clean)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_ok.returncode, 0)
        self.assertTrue(json.loads(p_ok.stdout)["ok"])

        # Dirty dir with local path, fake secrets, restricted source, symlink, raw jsonl
        dirty = self.root / "dirty_pkg"
        (dirty / "evidence").mkdir(parents=True)
        (dirty / "history").mkdir(parents=True)
        (dirty / "local_path.md").write_text("Found at /Users/alice/private/file.csv\n", encoding="utf-8")
        (dirty / "win_path.json").write_text(json.dumps({"p": "C:\\Users\\bob\\data.xlsx"}), encoding="utf-8")
        fake_sk = "sk-" + "a" * 24
        fake_gh = "ghp_" + "b" * 24
        fake_aws = "AKIA" + "1" * 16
        fake_priv = "BEGIN " + "PRIVATE KEY"
        (dirty / "secret1.txt").write_text(f"token={fake_sk}\n", encoding="utf-8")
        (dirty / "secret2.txt").write_text(f"gh={fake_gh}\n", encoding="utf-8")
        (dirty / "secret3.txt").write_text(f"aws={fake_aws}\n", encoding="utf-8")
        (dirty / "secret4.txt").write_text(f"-----{fake_priv}-----\n", encoding="utf-8")
        (dirty / "secret5.txt").write_text("Authorization: Bearer " + "z" * 24 + "\n", encoding="utf-8")
        (dirty / "secret6.json").write_text(json.dumps({"api_key": "realSecretVal99"}), encoding="utf-8")
        restricted_bytes = b"confidential nda binary content"
        restricted_sha = hashlib.sha256(restricted_bytes).hexdigest()
        (dirty / "evidence/renamed_copy.pdf").write_bytes(restricted_bytes)
        (dirty / "raw_session.jsonl").write_text(
            json.dumps({"type": "session_meta", "payload": {"id": "1"}}) + "\n", encoding="utf-8"
        )
        (dirty / "history/bad.jsonl").write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "thinking": "private"}) + "\n", encoding="utf-8"
        )
        (dirty / "link.txt").symlink_to(dirty / "secret1.txt")

        reg = self.root / "evidence-registry.json"
        reg.write_bytes(
            raw(
                {
                    "schema": "lca-evidence-registry/1",
                    "sources": [
                        {
                            "id": "s1",
                            "path": "enterprise/sources/nda.pdf",
                            "sha256": restricted_sha,
                            "external_upload_allowed": False,
                        }
                    ],
                }
            )
        )

        scan = hygiene_scan(dirty, registry_path=reg)
        self.assertFalse(scan["ok"])
        codes = {(v["path"], v["code"]) for v in scan["violations"]}
        self.assertIn(("local_path.md", "local_path"), codes)
        self.assertIn(("win_path.json", "local_path"), codes)
        for i in range(1, 7):
            self.assertIn((f"secret{i}.txt" if i < 6 else "secret6.json", "secret"), codes)
        self.assertIn(("evidence/renamed_copy.pdf", "restricted_source"), codes)
        self.assertIn(("raw_session.jsonl", "unsanitized_jsonl"), codes)
        self.assertIn(("history/bad.jsonl", "unsanitized_jsonl"), codes)
        self.assertIn(("link.txt", "symlink"), codes)

        p_fail = subprocess.run(
            [
                sys.executable,
                BIN / "production_audit.py",
                "--hygiene",
                str(dirty),
                "--registry",
                str(reg),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_fail.returncode, 1)
        self.assertFalse(json.loads(p_fail.stdout)["ok"])

    def test_materiality_check_and_self_eval_out(self):
        from production_audit import check_materiality

        # Ledger maps cutoff 1/2 on axis m; axis n has no cutoff mapping
        case_reviewed = self.review()
        # With E4 and round2_checked=False -> flagged
        meta_fail = {
            "mass@1": {
                "evidence_level": "E4",
                "round2_checked": False,
                "root_cause": "global proxy",
            }
        }
        m_fail = check_materiality({"base": case_reviewed}, evidence_meta=meta_fail, threshold=0.05)
        self.assertFalse(m_fail["ok"])
        self.assertTrue(any(g["code"] == "round2_remediation_required" for g in m_fail["gaps"]))
        self.assertTrue(any(g["code"] == "unmapped_cutoffs" and g["axis"] == "n" for g in m_fail["gaps"]))

        # Add mapping for cutoff 1/2 on axis n too and mark round2_checked=True -> passes!
        self.ledger["n"]["terms"] = [dict(id="zero_adj", port="1/2", amount=0)]
        case_clean = self.review()
        meta_ok = {"mass@1": {"evidence_level": "E4", "round2_checked": True}}
        m_ok = check_materiality({"base": case_clean}, evidence_meta=meta_ok, threshold=0.05)
        self.assertTrue(m_ok["ok"])
        self.assertEqual(m_ok["gaps"], [])
        self.assertEqual(len(m_ok["material_contributors"]), 1)

        # CLI --materiality + --self-eval-out isolation
        (self.run_dir / "values.json").write_bytes(raw(self.ledger))
        plan_path = self.root / "plan.json"
        plan_path.write_bytes(
            raw(
                {
                    "expected_models": [
                        {
                            "directory": "runs/one/work/base",
                            "values": "runs/one/work/base/values.json",
                            "product": "A",
                            "stage": "plant",
                            "scenario": "base",
                        }
                    ]
                }
            )
        )
        meta_file = self.root / "ev-meta.json"
        meta_file.write_bytes(raw(meta_fail))
        out_hint = self.root / "audit_out.json"
        p_fail = subprocess.run(
            [
                sys.executable,
                BIN / "production_audit.py",
                "--root",
                str(self.root),
                "--plan",
                str(plan_path),
                "--materiality",
                "--evidence-meta",
                str(meta_file),
                "--self-eval-out",
                str(out_hint),
            ],
            capture_output=True,
            text=True,
        )
        # Advisory --materiality never blocks exit code (overall_ok stays True)
        self.assertEqual(p_fail.returncode, 0)
        # Verify self_eval isolation auto-placed file inside self_eval/ with 0700 dir
        isolated = self.root / "self_eval" / "audit_out.json"
        self.assertTrue(isolated.is_file())
        self.assertEqual((self.root / "self_eval").stat().st_mode & 0o777, 0o700)
        self.assertFalse(out_hint.exists())
        saved = json.loads(isolated.read_text(encoding="utf-8"))
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["materiality"]["advisory"])
        self.assertFalse(saved["materiality"]["ok"])

        meta_file.write_bytes(raw(meta_ok))
        p_pass = subprocess.run(
            [
                sys.executable,
                BIN / "production_audit.py",
                "--root",
                str(self.root),
                "--plan",
                str(plan_path),
                "--materiality",
                "--evidence-meta",
                str(meta_file),
                "--self-eval-out",
                str(self.root / "self_eval" / "pass.json"),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_pass.returncode, 0)
        self.assertTrue((self.root / "self_eval" / "pass.json").is_file())
        self.assertTrue(json.loads(p_pass.stdout)["materiality"]["ok"])

    def test_materiality_rejects_non_bool_round2_checked(self):
        from production_audit import check_materiality

        case_reviewed = self.review()
        for bad_val in ("false", "true", "no", 1, 0, None):
            with self.subTest(bad_val=bad_val), self.assertRaisesRegex(
                ValueError, "round2_checked must be a boolean"
            ):
                check_materiality(
                    {"base": case_reviewed},
                    evidence_meta={
                        "mass@1": {
                            "evidence_level": "E4",
                            "round2_checked": bad_val,
                        }
                    },
                    threshold=0.05,
                )

    def test_hygiene_scan_extensionless_and_exported_prefixes(self):
        from production_audit import hygiene_scan

        pkg = self.root / "ext_pkg"
        for sub in ("evidence", "notes/supplements", "self_eval"):
            (pkg / sub).mkdir(parents=True)
        # Extensionless text files with leaks must be caught
        (pkg / "README").write_text("Built at /Users/alice/work/repo\n", encoding="utf-8")
        (pkg / "credentials").write_text("api_key=realSecretVal99\n", encoding="utf-8")
        (pkg / "Dockerfile").write_text("ENV SECRET_TOKEN=realSecretVal88\n", encoding="utf-8")
        # Binary extensionless file (with NUL byte) should NOT false-positive
        (pkg / "binary_blob").write_bytes(b"\x00\x01/Users/alice/not_text\x00")
        # Restricted files matched by path (no sha256 in registry) across exported prefixes
        (pkg / "evidence/nda_ev.bin").write_bytes(b"ev")
        (pkg / "notes/supplements/nda_sup.md").write_text("sup\n", encoding="utf-8")
        (pkg / "notes/nda_note.md").write_text("note\n", encoding="utf-8")
        (pkg / "self_eval/nda_se.json").write_text("{}\n", encoding="utf-8")

        reg = self.root / "prefix-registry.json"
        reg.write_bytes(
            raw(
                {
                    "schema": "lca-evidence-registry/1",
                    "sources": [
                        {"id": "r1", "path": "nda_ev.bin", "external_upload_allowed": False},
                        {"id": "r2", "path": "nda_sup.md", "external_upload_allowed": False},
                        {"id": "r3", "path": "nda_note.md", "external_upload_allowed": False},
                        {"id": "r4", "path": "nda_se.json", "external_upload_allowed": False},
                    ],
                }
            )
        )
        scan = hygiene_scan(pkg, registry_path=reg)
        self.assertFalse(scan["ok"])
        codes = {(v["path"], v["code"]) for v in scan["violations"]}
        self.assertIn(("README", "local_path"), codes)
        self.assertIn(("credentials", "secret"), codes)
        self.assertIn(("Dockerfile", "secret"), codes)
        self.assertNotIn(("binary_blob", "local_path"), codes)
        self.assertIn(("evidence/nda_ev.bin", "restricted_source"), codes)
        self.assertIn(("notes/supplements/nda_sup.md", "restricted_source"), codes)
        self.assertIn(("notes/nda_note.md", "restricted_source"), codes)
        self.assertIn(("self_eval/nda_se.json", "restricted_source"), codes)

    def test_sanitize_text_bare_system_tags_and_midstring_agents_marker(self):
        from production_audit import RAW_SESSION_CONTENT_RE, hygiene_scan, sanitize_text

        samples = [
            "prefix <SYSTEM_MESSAGE> unclosed hidden text",
            "prefix </SYSTEM_MESSAGE> trailing",
            "prefix <environment_context> unclosed",
            "prefix </ADDITIONAL_METADATA> trailing",
            "quoted mid-string # AGENTS.md instructions for repo",
            "# AGENTS.md instructions\nline 2 secret",
            "paired <SYSTEM_MESSAGE>secret</SYSTEM_MESSAGE> ok",
        ]
        hist_dir = self.root / "sanitized_pkg" / "history"
        hist_dir.mkdir(parents=True)
        lines = []
        for idx, sample in enumerate(samples):
            cleaned = sanitize_text(sample)
            self.assertNotIn("<SYSTEM_MESSAGE>", cleaned)
            self.assertNotIn("</SYSTEM_MESSAGE>", cleaned)
            self.assertNotIn("# AGENTS.md instructions", cleaned)
            self.assertIsNone(RAW_SESSION_CONTENT_RE.search(cleaned))
            lines.append(
                json.dumps(
                    {
                        "at": "2026-12-21T00:00:00Z",
                        "actor": "user",
                        "kind": "user",
                        "text": cleaned,
                        "turn": idx,
                    }
                )
            )
        (hist_dir / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        scan = hygiene_scan(self.root / "sanitized_pkg")
        self.assertTrue(scan["ok"], scan["violations"])

    def test_method_name_binding_manifest_alias_and_require_methods(self):
        from production_audit import _load_manifest_methods, portfolio

        # Build synthetic staticCache with an aliased method ID (mirrors EF3.1 cache)
        sc = self.root / "static_cache"
        (sc / "lciamethods").mkdir(parents=True)
        (sc / "lciamethods/cache_manifest.json").write_bytes(
            raw(
                {
                    "release_ready": True,
                    "methods": [
                        {
                            "method_id": "alias-id",
                            "method_version": "01.01.000",
                            "artifact_locator_id": "loc-id",
                            "artifact_filename": "loc-id_01.01.000.json.gz",
                        }
                    ],
                }
            )
        )
        (sc / "lciamethods/list.json").write_bytes(
            raw(
                {
                    "files": [
                        {
                            "filename": "loc-id_01.01.000.json.gz",
                            "id": "loc-id",
                            "version": "01.01.000",
                            "description": [
                                {"@xml:lang": "en", "#text": "Human toxicity, cancer_organics"},
                                {"@xml:lang": "zh", "#text": "人体毒性-致癌有机物"},
                            ],
                            "referenceQuantity": {
                                "common:shortDescription": {"@xml:lang": "en", "#text": "CTUh"}
                            },
                        }
                    ]
                }
            )
        )
        methods, _ = _load_manifest_methods(sc)
        self.assertEqual(methods[0]["id"], "alias-id")
        self.assertEqual(methods[0]["name"], "Human toxicity, cancer_organics")
        self.assertEqual(methods[0]["name_zh"], "人体毒性-致癌有机物")
        self.assertEqual(methods[0]["unit"], "CTUh")

        # Explicit axis name propagates into inspect() and zero_axes_summary
        self.prepared["numeric"]["methodAxes"][0]["name"] = "Climate change"
        self.prepared["numeric"]["methodAxes"][1]["name"] = "Human toxicity, cancer"
        self.result["preparedArtifactSha256"] = hashlib.sha256(raw(self.prepared)).hexdigest()
        for path, value in self.files().items():
            (self.run_dir / path).write_bytes(value)
        reviewed = self.review()
        self.assertEqual(reviewed["axes"]["m"]["name"], "Climate change")
        self.assertEqual(reviewed["axes"]["n"]["name"], "Human toxicity, cancer")

        # Build a second case with same process_id@version but DIFFERENT exchange amount -> identity collision
        run2 = self.root / "runs/two/work/alt"
        run2.mkdir(parents=True)
        p2 = json.loads(json.dumps(self.prepared))
        p2["model"]["instances"][0]["exchanges"][0]["amount"] = 999.0
        p2["numeric"]["c"] = [[0], [0]]  # both axes no_factor or no_active_inventory
        p2_raw = raw(p2)
        r2 = dict(
            modelHash="abc",
            preparedArtifactSha256=hashlib.sha256(p2_raw).hexdigest(),
            completeLciaScores=True,
            x=[1],
            g=[1],
            h=[0, 0],
        )
        it2 = [dict(**ax, amount=v) for ax, v in zip(p2["numeric"]["methodAxes"], r2["h"])]
        (run2 / "prepared.json").write_bytes(p2_raw)
        (run2 / "result.json").write_bytes(raw(r2))
        (run2 / "lcia_25.json").write_bytes(raw(it2))
        reviewed2 = inspect(lambda name: (run2 / name).read_bytes(), "flat")

        pf = portfolio({"c1": reviewed, "c2": reviewed2})
        self.assertTrue(pf["zero_axes_summary"]["n"]["all_zero"])
        self.assertEqual(pf["zero_axes_summary"]["n"]["by_reason"]["no_factor"], ["c1", "c2"])
        self.assertFalse(pf["zero_axes_summary"]["m"]["all_zero"])
        self.assertEqual(pf["zero_axes_summary"]["m"]["zero_cases"], 1)
        self.assertEqual(len(pf["identity_collisions"]), 1)
        self.assertEqual(pf["identity_collisions"][0]["process"], "mass@1")
        self.assertEqual(pf["identity_collisions"][0]["variant_count"], 2)

        # Identical exchanges across two cases must NOT produce identity_collisions
        pf_same = portfolio({"c1": reviewed, "c1_copy": reviewed})
        self.assertEqual(pf_same["identity_collisions"], [])

        # CLI --require-methods fails when requested axis is missing, passes when present
        p_miss = subprocess.run(
            [sys.executable, BIN / "production_audit.py", str(self.run_dir), "--require-methods", "m", "missing-axis"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_miss.returncode, 1)
        miss_json = json.loads(p_miss.stdout)
        self.assertFalse(miss_json["ok"])
        self.assertEqual(miss_json["missing_requested_axes"][str(self.run_dir)], ["missing-axis"])

        p_hit = subprocess.run(
            [sys.executable, BIN / "production_audit.py", str(self.run_dir), "--require-methods", "m", "n@1"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_hit.returncode, 0)
        hit_json = json.loads(p_hit.stdout)
        self.assertTrue(hit_json["ok"])
        self.assertEqual(hit_json["missing_requested_axes"], {})

    def test_resolve_method_names_reads_installed_methods_dict(self):
        import os
        from unittest import mock
        import production_audit as pa

        fake_uuid = "6209b35f-9447-40b5-b68c-a1099e3674a0"
        with mock.patch.dict(os.environ, {"TIANGONG_LCA_STATIC_CACHE": ""}, clear=False):
            with mock.patch.dict(pa._METHOD_META_CACHE, {}, clear=True):
                with mock.patch.object(
                    pa,
                    "installed_methods",
                    return_value={
                        "engine": "0.1.0",
                        "bundle": "1.2.4",
                        "methods": [{"id": fake_uuid, "version": "01.00.000", "name": "Climate change"}],
                        "aliases": [],
                    },
                ):
                    resolved = pa._resolve_method_names([fake_uuid])
                    self.assertEqual(resolved.get(fake_uuid), "Climate change")

    def test_canonical_name_conflict_detection_in_inspect_portfolio_and_background(self):
        from production_audit import background, portfolio

        acid_id = "b5c611c6-def3-11e6-bf01-fe55135034f3"
        self.prepared["numeric"]["methodAxes"][0]["id"] = acid_id
        self.prepared["numeric"]["methodAxes"][0]["name"] = "Resource use, fossils"  # forged!
        self.prepared["numeric"]["methodAxes"][0]["unit"] = "mol H+ eq"
        self.items[0]["id"] = acid_id
        self.items[0]["name"] = "Resource use, fossils"
        self.items[0]["unit"] = "mol H+ eq"
        self.result["preparedArtifactSha256"] = hashlib.sha256(raw(self.prepared)).hexdigest()
        canon = {acid_id: "Acidification"}
        rev = inspect(self.files().__getitem__, "flat", method_names=canon)
        self.assertEqual(rev["axes"][acid_id]["reported_name"], "Resource use, fossils")
        self.assertEqual(rev["axes"][acid_id]["canonical_name"], "Acidification")
        self.assertEqual(rev["axes"][acid_id]["name"], "Acidification")
        self.assertEqual(len(rev["review"]["name_mismatches"]), 1)
        self.assertEqual(rev["review"]["name_mismatches"][0]["reported_name"], "Resource use, fossils")
        pf = portfolio({"c1": rev})
        self.assertEqual(len(pf["name_mismatches"]), 1)
        self.assertEqual(pf["name_mismatches"][0]["case"], "c1")

        # Background comparison also catches forged reported name
        bg_path = self.root / "bg_bad_name.json"
        bg_path.write_bytes(
            raw({
                "complete": True,
                "source": {"id": "p1", "version": "1"},
                "publication": "v1",
                "data": {
                    "result": {"quantitativeReference": {"direction": "Output", "value": 1, "unit": {"name": "kg"}}},
                    "impacts": [{"method": {"id": acid_id, "version": "1", "unit": "mol H+ eq", "name": "Resource use, fossils"}, "amount": 2.0}],
                },
            })
        )
        bg = background([bg_path], method_names=canon)
        self.assertEqual(len(bg["name_mismatches"]), 1)
        self.assertEqual(bg["name_mismatches"][0]["canonical_name"], "Acidification")

    def test_materiality_driving_flows_coverage_scope_unannotated_and_grouping(self):
        from production_audit import check_materiality

        # Two processes:
        #   inst 1: bms@1 -> drives 3 axes via 3 distinct elementary flows (CO2, Cu, Ni)
        #   inst 2: grid@1 -> drives 1 axis via 5 elementary flows (top1=30%, top3=66%, residual=34%)
        #   inst 3: fg@1   -> unannotated foreground process contributing 90% on eutroph axis
        p_bms = dict(id="bms", version="1")
        p_grid = dict(id="grid", version="1")
        p_fg = dict(id="fg", version="1")
        f_prod = dict(id="prod", version="1")
        inv_axes = [
            dict(flow=dict(id="co2", version="01.00.000"), direction="Output", unit="kg"),
            dict(flow=dict(id="cu-res", version="03.00.004"), direction="Input", unit="kg"),
            dict(flow=dict(id="ni-air", version="03.00.004"), direction="Output", unit="kg"),
            dict(flow=dict(id="eco-1", version="03.00.004"), direction="Output", unit="kg"),
            dict(flow=dict(id="eco-2", version="03.00.004"), direction="Output", unit="kg"),
            dict(flow=dict(id="eco-3", version="03.00.004"), direction="Output", unit="kg"),
            dict(flow=dict(id="eco-4", version="03.00.004"), direction="Output", unit="kg"),
            dict(flow=dict(id="eco-5", version="03.00.004"), direction="Output", unit="kg"),
            dict(flow=dict(id="p-water", version="03.00.004"), direction="Output", unit="kg"),
        ]
        # Views order: 0=fg (ref), 1=bms, 2=grid -> x=[1, 1, 1]
        a_mat = [
            [0, 0, 0],
            [1, 0, 0],
            [1, 0, 0],
        ]
        b_mat = [
            [0, 35.0, 0],     # co2
            [0, 0.22, 0],     # cu-res
            [0, 0.000035, 0], # ni-air
            [0, 0, 30.0],     # eco-1 (30%)
            [0, 0, 20.0],     # eco-2 (20%)
            [0, 0, 16.0],     # eco-3 (16%)
            [0, 0, 17.0],     # eco-4 (17%) -> sorted top3 = 30 + 20 + 17 = 67%, residual = 33%
            [0, 0, 17.0],     # eco-5 (17%)
            [9.0, 1.0, 0],    # p-water: fg=90%, bms=10%
        ]
        c_mat = [
            [1.0, 0, 0, 0, 0, 0, 0, 0, 0],      # ax_gwp: Climate change
            [0, 0.00137, 0, 0, 0, 0, 0, 0, 0],  # ax_adpm: Mineral resource use
            [0, 0, 100.0, 0, 0, 0, 0, 0, 0],    # ax_tox: Cancer inorganics
            [0, 0, 0, 1, 1, 1, 1, 1, 0],        # ax_eco: Ecotoxicity, freshwater
            [0, 0, 0, 0, 0, 0, 0, 0, 1.0],      # ax_eut: Eutrophication, freshwater
        ]
        method_axes = [
            dict(id="ax_gwp", name="Climate change", unit="kg CO2e", version="1"),
            dict(id="ax_adpm", name="Resource use, minerals and metals", unit="kg Sb eq", version="1"),
            dict(id="ax_tox", name="Human toxicity, cancer_inorganics", unit="CTUh", version="1"),
            dict(id="ax_eco", name="Ecotoxicity, freshwater", unit="CTUe", version="1"),
            dict(id="ax_eut", name="Eutrophication, freshwater", unit="kg P eq", version="1"),
        ]
        g_vec = [sum(row) for row in b_mat]
        h_vec = [sum(c * g for c, g in zip(cr, g_vec)) for cr in c_mat]
        prep = dict(
            modelHash="multi",
            model=dict(
                reference=dict(instanceId="1", exchangeId="1"),
                instances=[
                    dict(id="1", process=p_fg, exchanges=[
                        dict(id="1", unit="kg", flow=f_prod, direction="Output"),
                        dict(id="2", unit="kg", flow=dict(id="sub1", version="1"), direction="Input"),
                        dict(id="3", unit="kg", flow=dict(id="sub2", version="1"), direction="Input"),
                    ]),
                    dict(id="2", process=p_bms, exchanges=[
                        dict(id="1", unit="kg", flow=dict(id="sub1", version="1"), direction="Output"),
                    ]),
                    dict(id="3", process=p_grid, exchanges=[
                        dict(id="1", unit="kg", flow=dict(id="sub2", version="1"), direction="Output"),
                    ]),
                ],
                connections=[
                    dict(supplier=dict(instanceId="2", exchangeId="1"), consumer=dict(instanceId="1", exchangeId="2")),
                    dict(supplier=dict(instanceId="3", exchangeId="1"), consumer=dict(instanceId="1", exchangeId="3")),
                ],
                cutoffs=[],
            ),
            numeric=dict(
                a=a_mat,
                b=b_mat,
                c=c_mat,
                views=[
                    dict(port=dict(instanceId="1", exchangeId="1")),
                    dict(port=dict(instanceId="2", exchangeId="1")),
                    dict(port=dict(instanceId="3", exchangeId="1")),
                ],
                reference=dict(unit="kg", flow=f_prod),
                inventoryAxes=inv_axes,
                methodAxes=method_axes,
                y=[1, 0, 0],
            ),
        )
        prep_raw = raw(prep)
        res = dict(
            modelHash="multi",
            preparedArtifactSha256=hashlib.sha256(prep_raw).hexdigest(),
            completeLciaScores=True,
            x=[1, 1, 1],
            g=g_vec,
            h=h_vec,
        )
        items = [dict(**ax, amount=val) for ax, val in zip(method_axes, h_vec)]
        mrun = self.root / "multi_run"
        mrun.mkdir()
        (mrun / "prepared.json").write_bytes(prep_raw)
        (mrun / "result.json").write_bytes(raw(res))
        (mrun / "lcia_25.json").write_bytes(raw(items))

        # Default top_flows_limit=3 truncates 5-flow grid to 3 and reports exact coverage/residual
        rev = inspect(lambda name: (mrun / name).read_bytes(), "flat")
        eco_drv = rev["axes"]["ax_eco"]["process_driving_flows"]["grid@1"]
        self.assertEqual(eco_drv["flow_count"], 5)
        self.assertEqual(len(eco_drv["flows"]), 3)
        self.assertEqual(eco_drv["truncated_flow_count"], 2)
        self.assertAlmostEqual(eco_drv["top1_share"], 0.30, places=6)
        self.assertAlmostEqual(eco_drv["top3_coverage"], 0.67, places=6)
        self.assertAlmostEqual(eco_drv["residual_share"], 0.33, places=6)
        self.assertAlmostEqual(eco_drv["net_to_gross_ratio"], 1.0, places=6)

        # CLI --top-flows 0 expands all 5 driving flows
        meta = {
            "schema": "lca-evidence-meta/1",
            "processes": {
                "bms@1": {
                    "name": "UP_BMS",
                    "evidence_level": "E4",
                    "round2_checked": True,
                    "note": "Carbon range checked: 15-40 kg CO2e/kg",
                },
                "grid@1": {
                    "name": "UP_GRID",
                    "evidence_level": "E3",
                    "round2_checked": True,
                    "covered_axes": ["Ecotoxicity, freshwater"],
                    "covered_flows": ["eco-2@03.00.004"],
                    "note": "Checked secondary flow only",
                },
            },
        }
        meta_file = self.root / "multi-meta.json"
        meta_file.write_bytes(raw(meta))
        proc_exp = subprocess.run(
            [
                sys.executable,
                BIN / "production_audit.py",
                str(mrun),
                "--materiality",
                "--evidence-meta",
                str(meta_file),
                "--top-flows",
                "0",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_exp.returncode, 0, proc_exp.stderr)
        exp_payload = json.loads(proc_exp.stdout)
        exp_eco = exp_payload["cases"][str(mrun)]["axes"]["ax_eco"]["process_driving_flows"]["grid@1"]
        self.assertEqual(len(exp_eco["flows"]), 5)
        self.assertEqual(exp_eco["truncated_flow_count"], 0)

        # Materiality observer checks
        mat = check_materiality({"p8": rev}, evidence_meta=meta, threshold=0.05)
        self.assertTrue(mat["ok"])
        self.assertTrue(mat["advisory"])
        self.assertEqual(mat["gaps"], [])
        self.assertEqual(mat["summary"]["total_material_rows"], 6)
        self.assertEqual(mat["summary"]["annotated_rows"], 5)
        self.assertEqual(mat["summary"]["unannotated_rows"], 1)
        self.assertEqual(mat["summary"]["checked_rows"], 5)
        self.assertEqual(mat["summary"]["unique_processes"], 3)
        self.assertEqual(mat["summary"]["group_count"], 6)
        self.assertEqual(mat["summary"]["top1_below_half_rows"], 1)
        self.assertEqual(mat["summary"]["top3_below_80pct_rows"], 1)

        # Unannotated 90% foreground process is surfaced explicitly
        self.assertEqual(len(mat["unannotated_contributors"]), 1)
        un = mat["unannotated_contributors"][0]
        self.assertEqual(un["process"], "fg@1")
        self.assertEqual(un["axis"], "ax_eut")
        self.assertAlmostEqual(un["share"], 0.90, places=6)

        # BMS passthrough note + process_level_unscoped across all 4 axes it drives
        by_key = {(r["axis"], r["process"]): r for r in mat["material_contributors"]}
        for ax_id, exp_flow in (
            ("ax_gwp", "co2@01.00.000|Output|kg"),
            ("ax_adpm", "cu-res@03.00.004|Input|kg"),
            ("ax_tox", "ni-air@03.00.004|Output|kg"),
        ):
            row = by_key[(ax_id, "bms@1")]
            self.assertEqual(row["coverage_scope"], "process_level_unscoped")
            self.assertEqual(row["note"], "Carbon range checked: 15-40 kg CO2e/kg")
            self.assertEqual(row["process_name"], "UP_BMS")
            self.assertEqual(row["driving_flows"][0]["key"], exp_flow)

        # Grid matched axis + secondary (non-primary) flow -> scoped_partial
        self.assertEqual(by_key[("ax_eco", "grid@1")]["coverage_scope"], "scoped_partial")
        # Navigation summaries carry navigation_only=True and explicit peak trigger anchors
        self.assertTrue(all(g["navigation_only"] for g in mat["grouped_summary"]))
        self.assertTrue(all(p["navigation_only"] for p in mat["process_summary"]))
        ps_by_proc = {p["process"]: p for p in mat["process_summary"]}
        self.assertEqual(ps_by_proc["fg@1"]["peak_case"], "p8")
        self.assertEqual(ps_by_proc["fg@1"]["peak_axis"], "ax_eut")
        self.assertEqual(ps_by_proc["fg@1"]["peak_axis_name"], "Eutrophication, freshwater")
        self.assertAlmostEqual(ps_by_proc["fg@1"]["peak_share"], 0.90, places=6)
        self.assertEqual(ps_by_proc["fg@1"]["peak_driving_flow"]["key"], "p-water@03.00.004|Output|kg")
        self.assertEqual(ps_by_proc["grid@1"]["peak_axis_name"], "Ecotoxicity, freshwater")
        self.assertEqual(set(ps_by_proc["grid@1"]["peak_driving_flow"].keys()), {"axis", "key"})
        # Deterministic tie-breaking: bms@1 has share=1.0 on ax_adpm, ax_gwp, ax_tox -> earliest sorted axis wins
        self.assertEqual(ps_by_proc["bms@1"]["peak_axis"], "ax_adpm")
        self.assertEqual(ps_by_proc["bms@1"]["peak_axis_name"], "Resource use, minerals and metals")

        # Verify scoped_match vs scoped_other when BMS declares covered_axes=["Climate change"]
        meta_scoped = {
            "bms@1": {
                "evidence_level": "E4",
                "round2_checked": True,
                "covered_axes": ["Climate change"],
                "note": "Carbon only",
            }
        }
        mat_scoped = check_materiality({"p8": rev}, evidence_meta=meta_scoped, threshold=0.05)
        sc_by_key = {(r["axis"], r["process"]): r for r in mat_scoped["material_contributors"]}
        self.assertEqual(sc_by_key[("ax_gwp", "bms@1")]["coverage_scope"], "scoped_match")
        self.assertEqual(sc_by_key[("ax_adpm", "bms@1")]["coverage_scope"], "scoped_other")
        self.assertEqual(sc_by_key[("ax_tox", "bms@1")]["coverage_scope"], "scoped_other")

    def test_materiality_multirow_grouping_canceling_flows_legacy_and_bad_meta(self):
        from production_audit import check_materiality

        # 1. Falsy non-dict evidence_meta must be rejected (never silently coerced to {})
        reviewed = self.review()
        for bad_meta in ([], "", 0, False):
            with self.subTest(bad_meta=bad_meta), self.assertRaisesRegex(
                ValueError, "invalid evidence_meta"
            ):
                check_materiality({"base": reviewed}, evidence_meta=bad_meta)

        # 2. Canceling/negative flows: +10, -9, +1, -0.5 -> net=1.5, gross=20.5, top3=20/20.5
        ref = dict(id="mix", version="1")
        port = dict(instanceId="1", exchangeId="1")
        inv_axes = [
            dict(flow=dict(id=f"f{i}", version="1"), direction="Output", unit="kg")
            for i in range(1, 5)
        ]
        prep = dict(
            modelHash="cancel",
            model=dict(
                reference=port,
                instances=[
                    dict(
                        id="1",
                        process=ref,
                        exchanges=[dict(id="1", unit="kg", flow=ref, direction="Output")],
                    )
                ],
                connections=[],
                cutoffs=[],
            ),
            numeric=dict(
                a=[[0]],
                b=[[10.0], [-9.0], [1.0], [-0.5]],
                c=[[1.0, 1.0, 1.0, 1.0]],
                views=[dict(port=port)],
                reference=dict(unit="kg", flow=ref),
                inventoryAxes=inv_axes,
                methodAxes=[dict(id="ax1", name="Climate change", unit="kg CO2e", version="1")],
                y=[1],
            ),
        )
        prep_raw = raw(prep)
        calc = dict(
            modelHash="cancel",
            preparedArtifactSha256=hashlib.sha256(prep_raw).hexdigest(),
            completeLciaScores=True,
            x=[1],
            g=[10.0, -9.0, 1.0, -0.5],
            h=[1.5],
        )
        items = [dict(id="ax1", name="Climate change", unit="kg CO2e", version="1", amount=1.5)]
        c_files = {
            "prepared.json": prep_raw,
            "result.json": raw(calc),
            "lcia_25.json": raw(items),
        }
        c_rev = inspect(c_files.__getitem__, "flat")
        drv = c_rev["axes"]["ax1"]["process_driving_flows"]["mix@1"]
        self.assertEqual(drv["flow_count"], 4)
        self.assertAlmostEqual(drv["top1_share"], 10.0 / 20.5, places=6)
        self.assertAlmostEqual(drv["top3_coverage"], 20.0 / 20.5, places=6)
        self.assertAlmostEqual(drv["residual_share"], 0.5 / 20.5, places=6)
        self.assertAlmostEqual(drv["net_to_gross_ratio"], 1.5 / 20.5, places=6)

        # 3. Multi-row grouping across 2 cases merges cleanly & omits per-row contribution/share
        c_rev2 = json.loads(json.dumps(c_rev))
        c_rev2["axes"]["ax1"]["process_driving_flows"]["mix@1"]["top1_share"] = 0.85
        c_rev2["axes"]["ax1"]["process_driving_flows"]["mix@1"]["top3_coverage"] = 1.0
        c_rev2["axes"]["ax1"]["process_driving_flows"]["mix@1"]["residual_share"] = 0.0
        c_rev2["axes"]["ax1"]["process_driving_flows"]["mix@1"]["flows"][0]["contribution"] = 99.0
        c_rev2["axes"]["ax1"]["process_driving_flows"]["mix@1"]["flows"][0]["share_in_process_abs"] = 0.85
        mat_multi = check_materiality(
            {"case_a": c_rev, "case_b": c_rev2},
            evidence_meta={"mix@1": {"evidence_level": "E3", "round2_checked": True, "note": "Shared mix"}},
        )
        self.assertEqual(mat_multi["summary"]["total_material_rows"], 2)
        self.assertEqual(mat_multi["summary"]["group_count"], 1)
        grp = mat_multi["grouped_summary"][0]
        self.assertEqual(grp["row_count"], 2)
        self.assertEqual(grp["case_count"], 2)
        self.assertAlmostEqual(grp["min_primary_share"], 10.0 / 20.5, places=6)
        self.assertAlmostEqual(grp["max_residual_share"], 0.5 / 20.5, places=6)
        self.assertEqual(set(grp["primary_driving_flow"].keys()), {"axis", "key"})
        self.assertNotIn("contribution", grp["primary_driving_flow"])
        self.assertNotIn("share_in_process_abs", grp["primary_driving_flow"])

        # 4. Legacy case dict without process_driving_flows does not crash
        legacy = json.loads(json.dumps(c_rev))
        del legacy["axes"]["ax1"]["process_driving_flows"]
        mat_leg = check_materiality({"old": legacy})
        self.assertEqual(mat_leg["material_contributors"][0]["driving_flows"], [])
        self.assertEqual(mat_leg["material_contributors"][0]["driving_flow_count"], 0)
        self.assertIsNone(mat_leg["grouped_summary"][0]["primary_driving_flow"])
