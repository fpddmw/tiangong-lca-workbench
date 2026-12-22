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
