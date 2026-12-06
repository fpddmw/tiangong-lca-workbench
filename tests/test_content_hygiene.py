from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

from dataset_checks import bilingual_glossary as bg
from dataset_checks import content_hygiene as ch


def _global_ref(
    ref_type: str,
    uuid: str,
    *,
    en: str | None = "Reference label",
    zh: str | None = "引用标签",
    version: str = "01.01.000",
) -> dict:
    short_desc = []
    if en is not None:
        short_desc.append({"@xml:lang": "en", "#text": en})
    if zh is not None:
        short_desc.append({"@xml:lang": "zh", "#text": zh})
    ref = {
        "@type": ref_type,
        "@refObjectId": uuid,
        "@version": version,
    }
    if short_desc:
        ref["common:shortDescription"] = short_desc
    return ref


def _make_dataset(
    kind: str,
    *,
    version: str = "01.01.000",
    timestamp: str = "2026-12-01T10:00:00Z",
    ref_zh: str | None = "天工LCA数据团队",
    ref_en: str | None = "Tiangong LCA Data Working Group",
    predecessor_version: str | None = None,
    permanent_uri: str | None = None,
) -> dict:
    root_map = {
        "process": ("processDataSet", "processInformation"),
        "flow": ("flowDataSet", "flowInformation"),
        "source": ("sourceDataSet", "sourceInformation"),
        "contact": ("contactDataSet", "contactInformation"),
        "unitgroup": ("unitGroupDataSet", "unitGroupInformation"),
        "flowproperty": ("flowPropertyDataSet", "flowPropertiesInformation"),
        "lifecyclemodel": ("lifeCycleModelDataSet", "lifeCycleModelInformation"),
    }
    root_key, info_key = root_map[kind]
    uuid = "11111111-2222-4333-8444-555555555555"

    pub: dict = {
        "common:dataSetVersion": version,
        "common:referenceToOwnershipOfDataSet": _global_ref(
            "contact data set",
            "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
            en=ref_en,
            zh=ref_zh,
            version="01.00.001",
        ),
    }
    if permanent_uri is not None:
        pub["common:permanentDataSetURI"] = permanent_uri
    if predecessor_version is not None:
        pub["common:referenceToPrecedingDataSetVersion"] = _global_ref(
            f"{kind} data set",
            uuid,
            en="Preceding version",
            zh="前序版本",
            version=predecessor_version,
        )

    dsi: dict = {"common:UUID": uuid}
    if kind in ("process", "flow", "lifecyclemodel"):
        dsi["name"] = {
            "baseName": [
                {"@xml:lang": "en", "#text": "Sample industrial steel"},
                {"@xml:lang": "zh", "#text": "示例工业钢材"},
            ],
            "treatmentStandardsRoutes": [
                {"@xml:lang": "en", "#text": "hot-rolled route"},
                {"@xml:lang": "zh", "#text": "热轧工艺路线"},
            ],
            "mixAndLocationTypes": [
                {"@xml:lang": "en", "#text": "production mix, at plant"},
                {"@xml:lang": "zh", "#text": "生产混合，出厂"},
            ],
        }
    elif kind == "source":
        dsi["common:shortName"] = [
            {"@xml:lang": "en", "#text": "Reference handbook 2026"},
            {"@xml:lang": "zh", "#text": "2026 年参考手册"},
        ]
        dsi["common:sourceCitation"] = "Author A (2026). Clean industrial inventory handbook."
    else:
        dsi["common:name"] = [
            {"@xml:lang": "en", "#text": f"Standard {kind} entry"},
            {"@xml:lang": "zh", "#text": f"标准{kind}条目"},
        ]

    return {
        root_key: {
            info_key: {"dataSetInformation": dsi},
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": timestamp},
                "publicationAndOwnership": pub,
            },
        }
    }


def _make_full_flow(
    *,
    version: str = "01.01.000",
    timestamp: str = "2026-12-01T10:00:00Z",
) -> dict:
    uuid = "aaaaaaaa-1111-4111-8111-111111111111"
    return {
        "flowDataSet": {
            "flowInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid,
                    "name": {
                        "baseName": [
                            {"@xml:lang": "en", "#text": "Refined copper"},
                            {"@xml:lang": "zh", "#text": "精炼铜"},
                        ],
                        "treatmentStandardsRoutes": [
                            {"@xml:lang": "en", "#text": "electrolytic refining"},
                            {"@xml:lang": "zh", "#text": "电解精炼"},
                        ],
                        "mixAndLocationTypes": [
                            {"@xml:lang": "en", "#text": "production mix, at plant"},
                            {"@xml:lang": "zh", "#text": "生产混合，出厂"},
                        ],
                    },
                    "classificationInformation": {
                        "common:classification": {
                            "@name": "CPC",
                            "common:class": [
                                {"@level": "0", "@classId": "4", "#text": "Metal products"},
                                {"@level": "1", "@classId": "41", "#text": "Basic metals"},
                            ],
                        }
                    },
                    "common:generalComment": [
                        {"@xml:lang": "en", "#text": "Refined copper product flow."},
                        {"@xml:lang": "zh", "#text": "精炼铜产品流。"},
                    ],
                    "common:synonyms": [
                        {"@xml:lang": "en", "#text": "cathode copper"},
                        {"@xml:lang": "zh", "#text": "阴极铜"},
                    ],
                },
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "modellingAndValidation": {
                "LCIMethod": {"typeOfDataSet": "Product flow"},
                "complianceDeclarations": {
                    "compliance": {
                        "common:referenceToComplianceSystem": _global_ref(
                            "source data set",
                            "d92a1a12-2545-49e2-a585-55c259997756",
                            en="ILCD Data Network - Entry-level",
                            zh="ILCD 数据网络 - 入门级",
                            version="20.20.002",
                        ),
                        "common:approvalOfOverallCompliance": "Fully compliant",
                    }
                },
            },
            "administrativeInformation": {
                "dataEntryBy": {
                    "common:timeStamp": timestamp,
                    "common:referenceToPersonOrEntityEnteringTheData": _global_ref(
                        "contact data set",
                        "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                        en="Tiangong LCA Data Working Group",
                        zh="天工LCA数据团队",
                        version="01.00.001",
                    ),
                },
                "publicationAndOwnership": {
                    "common:dataSetVersion": version,
                    "common:permanentDataSetURI": (
                        f"https://lcdn.tiangong.earth/datasetdetail/flow.xhtml?uuid={uuid}&version={version}"
                    ),
                    "common:referenceToOwnershipOfDataSet": _global_ref(
                        "contact data set",
                        "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                        en="Tiangong LCA Data Working Group",
                        zh="天工LCA数据团队",
                        version="01.00.001",
                    ),
                },
            },
            "flowProperties": {
                "flowProperty": {
                    "@dataSetInternalID": "0",
                    "meanValue": "1.0",
                    "referenceToFlowPropertyDataSet": _global_ref(
                        "flow property data set",
                        "93a60a56-a3c8-11da-a746-0800200b9a66",
                        en="Mass",
                        zh="质量",
                        version="03.00.003",
                    ),
                }
            },
        }
    }


class ContentHygieneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_authoring_vs_in_place_update_mode_legacy_version_and_sentinel_timestamp(self) -> None:
        legacy_00 = _make_dataset(
            "process",
            version="00.00.001",
            timestamp="1900-01-01T00:00:00.000Z",
        )
        # Default mode="authoring" keeps both findings blocking.
        authoring_issues = ch.check_native_dataset_hygiene(legacy_00, "legacy_00.json")
        self.assertEqual(
            {i["code"] for i in authoring_issues},
            {"forbidden-dataset-version", "sentinel-timestamp"},
        )

        # mode="in_place_update" downgrades both to warnings and returns zero blocking issues.
        warnings_out: list[dict] = []
        in_place_issues = ch.check_native_dataset_hygiene(
            legacy_00,
            "legacy_00.json",
            mode="in_place_update",
            warnings=warnings_out,
        )
        self.assertEqual(in_place_issues, [])
        self.assertEqual(
            {w["code"] for w in warnings_out},
            {"forbidden-dataset-version", "sentinel-timestamp"},
        )
        self.assertTrue(all(w.get("severity") == "warning" for w in warnings_out))

        # Non-canonical initial version (e.g., 01.00.000 existing live PK) is also downgraded.
        legacy_01 = _make_dataset("process", version="01.00.000")
        self.assertEqual(
            [i["code"] for i in ch.check_native_dataset_hygiene(legacy_01, "legacy_01.json")],
            ["non-canonical-initial-version"],
        )
        warns_01: list[dict] = []
        self.assertEqual(
            ch.check_native_dataset_hygiene(
                legacy_01,
                "legacy_01.json",
                mode="in_place_update",
                warnings=warns_01,
            ),
            [],
        )
        self.assertEqual([w["code"] for w in warns_01], ["non-canonical-initial-version"])

        # True defects remain blocking even in in_place_update mode.
        broken = _make_dataset(
            "process",
            version="01.00.000",
            timestamp="1900-01-01T00:00:00Z",
            predecessor_version="01.00.000",
            permanent_uri="https://example.org/dataset?version=99.99.999",
        )
        broken["processDataSet"]["processInformation"]["dataSetInformation"]["name"]["baseName"][1]["#text"] = (
            "English only in zh"
        )
        warns_broken: list[dict] = []
        blocking_broken = ch.check_native_dataset_hygiene(
            broken,
            "broken.json",
            mode="in_place_update",
            warnings=warns_broken,
        )
        blocking_codes = {i["code"] for i in blocking_broken}
        self.assertEqual(
            blocking_codes,
            {
                "version-not-greater-than-predecessor",
                "permanent-uri-version-mismatch",
                "zh-missing-chinese",
            },
        )
        self.assertEqual([w["code"] for w in warns_broken], ["sentinel-timestamp"])

        # Unsupported mode raises ValueError.
        with self.assertRaises(ValueError):
            ch.check_native_dataset_hygiene(legacy_00, "legacy_00.json", mode="unknown")

    def test_flow_methodology_in_place_update_downgrades_legacy_version_and_sentinel(self) -> None:
        flow_doc = _make_full_flow(version="00.00.002", timestamp="1900-01-01T00:00:00Z")
        res_auth = ch.check_flow_methodology_and_bilingual(flow_doc, "flow.json", mode="authoring")
        self.assertEqual(
            {i["code"] for i in res_auth["issues"]},
            {"forbidden-dataset-version", "sentinel-timestamp"},
        )

        res_in_place = ch.check_flow_methodology_and_bilingual(flow_doc, "flow.json", mode="in_place_update")
        self.assertEqual(res_in_place["issues"], [])
        self.assertEqual(
            {w["code"] for w in res_in_place["warnings"]},
            {"forbidden-dataset-version", "sentinel-timestamp"},
        )

    def test_public_check_global_ref_short_descriptions_and_alias_all_dataset_types(self) -> None:
        # Backward-compatible private alias points to the public function.
        self.assertIs(ch._check_global_ref_short_descriptions, ch.check_global_ref_short_descriptions)

        all_kinds = (
            "process",
            "flow",
            "source",
            "contact",
            "unitgroup",
            "flowproperty",
            "lifecyclemodel",
        )
        for kind in all_kinds:
            with self.subTest(dataset_type=kind):
                # Monolingual GlobalReference (missing zh).
                doc_missing_zh = _make_dataset(kind, ref_en="English only owner", ref_zh=None)

                # Default check_global_ref_bilingual=False stays backward compatible.
                self.assertEqual(ch.check_native_dataset_hygiene(doc_missing_zh, f"{kind}.json"), [])

                # Opt-in check_global_ref_bilingual=True flags the incomplete GlobalReference.
                flagged = ch.check_native_dataset_hygiene(
                    doc_missing_zh,
                    f"{kind}.json",
                    check_global_ref_bilingual=True,
                )
                self.assertEqual([i["code"] for i in flagged], ["short-description-bilingual-incomplete"])
                self.assertEqual(flagged[0]["missing_languages"], ["zh"])

                # Direct public 2-arg call returns identical findings.
                direct = ch.check_global_ref_short_descriptions(doc_missing_zh, f"{kind}.json")
                self.assertEqual(direct, flagged)

                # Legacy 4-arg mutating call via alias produces identical findings.
                root_key = next(iter(doc_missing_zh))
                legacy_out: list[dict] = []
                ch._check_global_ref_short_descriptions(
                    doc_missing_zh[root_key],
                    f"/{root_key}",
                    f"{kind}.json",
                    legacy_out,
                )
                self.assertEqual(legacy_out, flagged)

                # Complete bilingual GlobalReference passes.
                doc_clean = _make_dataset(kind)
                self.assertEqual(
                    ch.check_native_dataset_hygiene(
                        doc_clean,
                        f"{kind}_ok.json",
                        check_global_ref_bilingual=True,
                    ),
                    [],
                )

    def test_check_source_citation_waf_warnings(self) -> None:
        # String sourceCitation with '<' or '>'.
        src_str = _make_dataset("source")
        src_str["sourceDataSet"]["sourceInformation"]["dataSetInformation"]["common:sourceCitation"] = (
            "Report on particulate matter <2.5 um."
        )
        warns = ch.check_source_citation_waf_warnings(src_str, "src_str.json")
        self.assertEqual([w["code"] for w in warns], ["source-citation-waf-chars"])

        # Dict sourceCitation with '>'.
        src_dict = _make_dataset("source")
        src_dict["sourceDataSet"]["sourceInformation"]["dataSetInformation"]["common:sourceCitation"] = {
            "@xml:lang": "en",
            "#text": "Purity > 99.5% specification",
        }
        self.assertEqual(
            [w["code"] for w in ch.check_source_citation_waf_warnings(src_dict, "src_dict.json")],
            ["source-citation-waf-chars"],
        )

        # List of localized dicts where one item has '<'.
        src_list = _make_dataset("source")
        src_list["sourceDataSet"]["sourceInformation"]["dataSetInformation"]["common:sourceCitation"] = [
            {"@xml:lang": "zh", "#text": "2026年工业排放标准"},
            {"@xml:lang": "en", "#text": "Emission limit <10 mg/m3"},
        ]
        self.assertEqual(
            [w["code"] for w in ch.check_source_citation_waf_warnings(src_list, "src_list.json")],
            ["source-citation-waf-chars"],
        )

        # Clean source citation & non-source dataset produce zero warnings.
        self.assertEqual(ch.check_source_citation_waf_warnings(_make_dataset("source"), "clean.json"), [])
        self.assertEqual(ch.check_source_citation_waf_warnings(_make_dataset("process"), "proc.json"), [])

    def test_aligned_untranslated_en_boilerplate_patterns(self) -> None:
        aligned_samples = (
            "液氨，at regional storehouse",
            "原铝锭，from virgin",
            "再生聚丙烯颗粒，from recycled",
            "工业辅助材料，unspecified",
            "电解铝，production mix",
            "城市电力，consumption mix",
            "氯碱工艺，at plant",
            "化学品，at regional storage",
            "铜材，market for",
        )
        for sample in aligned_samples:
            with self.subTest(sample=sample):
                doc = _make_dataset("process")
                doc["processDataSet"]["processInformation"]["dataSetInformation"]["name"]["baseName"][1][
                    "#text"
                ] = sample
                issues = ch.check_native_dataset_hygiene(doc, "bp.json")
                self.assertIn("zh-contains-untranslated-english", {i["code"] for i in issues})

        # Technical acronyms, standards, and properly localized Chinese terms must pass.
        clean_samples = (
            "液氨，区域仓库交货",
            "原铝锭，原生料制，纯度 99.7%（Al99.70）",
            "再生聚丙烯颗粒，再生料制，GB/T 2091-2008",
            "工业辅助材料，未指定，HDPE 包装，11.0 MPaG",
        )
        for sample in clean_samples:
            with self.subTest(clean_sample=sample):
                doc = _make_dataset("process")
                doc["processDataSet"]["processInformation"]["dataSetInformation"]["name"]["baseName"][1][
                    "#text"
                ] = sample
                self.assertEqual(ch.check_native_dataset_hygiene(doc, "clean_bp.json"), [])

    def test_bilingual_glossary_schema_loader_and_hygiene_integrity(self) -> None:
        glossary = bg.load_bilingual_glossary()
        self.assertEqual(glossary["schema"], bg.SCHEMA)
        self.assertEqual(bg.validate_bilingual_glossary(glossary), [])

        # Verify ISO-3166, LCA regions, and power grids coverage.
        geo_map = bg.get_geography_map(glossary)
        self.assertGreaterEqual(len(glossary["geographies"]["iso_3166"]), 140)
        self.assertGreaterEqual(len(glossary["geographies"]["lca_regions"]), 15)
        self.assertGreaterEqual(len(glossary["geographies"]["power_grids"]), 13)
        self.assertEqual(bg.lookup_geography_zh("CN", glossary), "中国")
        self.assertEqual(bg.lookup_geography_zh("GLO", glossary), "全球")
        self.assertEqual(bg.lookup_geography_zh("RoW", glossary), "世界其他地区")
        self.assertEqual(bg.lookup_geography_zh("ENTSO-E", glossary), "欧洲输电系统运营商联盟电网（ENTSO-E）")
        self.assertEqual(bg.lookup_geography_zh("WECC", glossary), "北美西部电网（WECC）")
        self.assertEqual(geo_map["HK"], "中国香港")
        self.assertIsNone(bg.lookup_geography_zh("UNKNOWN_CODE", glossary))

        # Verify locked ILCD/TIDAS administrative shortDescriptions & standard LCA terms.
        self.assertEqual(
            bg.lookup_term_zh("administrative_short_descriptions", "ILCD format", glossary),
            "ILCD 格式",
        )
        self.assertEqual(
            bg.lookup_term_zh("administrative_short_descriptions", "ilcd format", glossary),
            "ILCD 格式",
        )
        self.assertEqual(
            bg.lookup_term_zh("flow_properties", "Goods transport (mass*distance)", glossary),
            "货物运输（质量×距离）",
        )
        self.assertEqual(
            bg.lookup_term_zh("treatment_standards_routes", "from recycled", glossary),
            "再生料制",
        )
        self.assertEqual(
            bg.lookup_term_zh("mix_and_location_types", "at regional storehouse", glossary),
            "区域仓库交货",
        )
        with self.assertRaises(ValueError):
            bg.lookup_term_zh("nonexistent_section", "Mass", glossary)

        # Ensure loader returns a copy so caller mutations do not pollute subsequent loads.
        glossary["geographies"]["iso_3166"]["CN"] = "MUTATED"
        fresh = bg.load_bilingual_glossary()
        self.assertEqual(fresh["geographies"]["iso_3166"]["CN"], "中国")

        # Verify zero machine-local paths or internal workflow markers in the raw glossary JSON file.
        from repository import PERSONAL_INSTALLATION

        raw_bytes = bg.DEFAULT_GLOSSARY_PATH.read_bytes()
        self.assertIsNone(PERSONAL_INSTALLATION.search(raw_bytes))
        raw_text = raw_bytes.decode("utf-8")
        for forbidden in ("TIDAS_IMPORT_PLACEHOLDER", "Draft MINT-", "Swiss Federal Administration"):
            self.assertNotIn(forbidden, raw_text)

        # Verify validator rejects malformed glossaries.
        bad_schema = copy.deepcopy(fresh)
        bad_schema["schema"] = "wrong.schema"
        self.assertTrue(bg.validate_bilingual_glossary(bad_schema))

        bad_dup_geo = copy.deepcopy(fresh)
        bad_dup_geo["geographies"]["lca_regions"]["CN"] = "重复中国"
        self.assertTrue(any("Duplicate geography code" in e for e in bg.validate_bilingual_glossary(bad_dup_geo)))

        bad_no_cjk = copy.deepcopy(fresh)
        bad_no_cjk["flow_properties"]["Mass"] = "Mass only"
        self.assertTrue(any("no CJK" in e for e in bg.validate_bilingual_glossary(bad_no_cjk)))

        bad_boilerplate = copy.deepcopy(fresh)
        bad_boilerplate["mix_and_location_types"]["at plant"] = "出厂 at regional storehouse"
        self.assertTrue(
            any("untranslated English boilerplate" in e for e in bg.validate_bilingual_glossary(bad_boilerplate))
        )

    def test_cli_entrypoint_json_pass_fail_modes_and_directory_scan(self) -> None:
        cli_script = BIN_DIR / "dataset_checks" / "content_hygiene.py"

        # 1. Clean single file -> exit 0.
        clean_path = self.root / "clean_process.json"
        clean_path.write_text(json.dumps(_make_dataset("process"), ensure_ascii=False), encoding="utf-8")
        proc_ok = subprocess.run(
            [sys.executable, str(cli_script), "--input", str(clean_path), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr or proc_ok.stdout)
        rep_ok = json.loads(proc_ok.stdout)
        self.assertTrue(rep_ok["ok"])
        self.assertEqual(rep_ok["schema"], ch.CLI_SCHEMA)
        self.assertEqual(rep_ok["summary"]["datasets_checked"], 1)
        self.assertEqual(rep_ok["summary"]["issue_count"], 0)

        # 2. Legacy dataset fails in authoring mode (exit 1) and passes in in_place_update mode (exit 0).
        legacy_path = self.root / "legacy_unitgroup.json"
        legacy_path.write_text(
            json.dumps(
                _make_dataset("unitgroup", version="00.00.001", timestamp="1900-01-01T00:00:00Z"),
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc_fail = subprocess.run(
            [
                sys.executable,
                str(cli_script),
                "--input",
                str(legacy_path),
                "--dataset-type",
                "unitgroup",
                "--mode",
                "authoring",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_fail.returncode, 1)
        rep_fail = json.loads(proc_fail.stdout)
        self.assertFalse(rep_fail["ok"])
        self.assertEqual(
            {i["code"] for i in rep_fail["issues"]},
            {"forbidden-dataset-version", "sentinel-timestamp"},
        )

        proc_in_place = subprocess.run(
            [
                sys.executable,
                str(cli_script),
                "--input",
                str(legacy_path),
                "--dataset-type",
                "unitgroup",
                "--mode",
                "in_place_update",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_in_place.returncode, 0, proc_in_place.stderr or proc_in_place.stdout)
        rep_in_place = json.loads(proc_in_place.stdout)
        self.assertTrue(rep_in_place["ok"])
        self.assertEqual(rep_in_place["issues"], [])
        self.assertEqual(
            {w["code"] for w in rep_in_place["warnings"]},
            {"forbidden-dataset-version", "sentinel-timestamp"},
        )

        # 3. --check-global-refs toggles GlobalReference bilingual enforcement.
        ref_path = self.root / "mono_ref_flowproperty.json"
        ref_path.write_text(
            json.dumps(_make_dataset("flowproperty", ref_zh=None), ensure_ascii=False),
            encoding="utf-8",
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_no_refs = ch.main(["--input", str(ref_path), "--json"])
        self.assertEqual(rc_no_refs, 0)
        self.assertTrue(json.loads(buf.getvalue())["ok"])
        proc_refs = subprocess.run(
            [
                sys.executable,
                str(cli_script),
                "--input",
                str(ref_path),
                "--check-global-refs",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_refs.returncode, 1)
        rep_refs = json.loads(proc_refs.stdout)
        self.assertEqual(
            [i["code"] for i in rep_refs["issues"]],
            ["short-description-bilingual-incomplete"],
        )

        # 4. Single-file --dataset-type mismatch fails closed (exit 1).
        proc_mismatch = subprocess.run(
            [
                sys.executable,
                str(cli_script),
                "--input",
                str(clean_path),
                "--dataset-type",
                "flow",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_mismatch.returncode, 1)
        rep_mismatch = json.loads(proc_mismatch.stdout)
        self.assertEqual([i["code"] for i in rep_mismatch["issues"]], ["dataset-type-mismatch"])

        # 5. Directory scan with mixed types, envelope wrapper, source WAF warning, and type filter.
        bundle = self.root / "bundle"
        (bundle / "processes").mkdir(parents=True)
        (bundle / "sources").mkdir(parents=True)
        (bundle / "manifest.json").write_text(json.dumps({"note": "non-dataset metadata"}), encoding="utf-8")
        (bundle / "processes" / "p1.json").write_text(
            json.dumps({"json_ordered": _make_dataset("process")}, ensure_ascii=False),
            encoding="utf-8",
        )
        src_waf = _make_dataset("source")
        src_waf["sourceDataSet"]["sourceInformation"]["dataSetInformation"]["common:sourceCitation"] = "PM <10 um"
        (bundle / "sources" / "s1.json").write_text(json.dumps(src_waf, ensure_ascii=False), encoding="utf-8")

        proc_dir = subprocess.run(
            [sys.executable, str(cli_script), "--input", str(bundle), "--dataset-type", "auto", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_dir.returncode, 0, proc_dir.stderr or proc_dir.stdout)
        rep_dir = json.loads(proc_dir.stdout)
        self.assertTrue(rep_dir["ok"])
        self.assertEqual(rep_dir["summary"]["datasets_checked"], 2)
        self.assertEqual([w["code"] for w in rep_dir["warnings"]], ["source-citation-waf-chars"])

        # Filter directory to process only -> checks 1 dataset and ignores source warning.
        proc_dir_proc = subprocess.run(
            [sys.executable, str(cli_script), "--input", str(bundle), "--dataset-type", "process", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_dir_proc.returncode, 0)
        rep_dir_proc = json.loads(proc_dir_proc.stdout)
        self.assertEqual(rep_dir_proc["summary"]["datasets_checked"], 1)
        self.assertEqual(rep_dir_proc["warnings"], [])

        # 6. Missing input path returns exit 1.
        proc_missing = subprocess.run(
            [sys.executable, str(cli_script), "--input", str(self.root / "does_not_exist.json"), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_missing.returncode, 1)
        self.assertEqual([i["code"] for i in json.loads(proc_missing.stdout)["issues"]], ["input-not-found"])

        # 7. JSONL input with multiple wrapped rows passes cleanly.
        jsonl_path = self.root / "rows.jsonl"
        jsonl_path.write_text(
            "\n".join(
                [
                    json.dumps({"json_ordered": _make_dataset("process")}, ensure_ascii=False),
                    json.dumps({"json": _make_dataset("contact")}, ensure_ascii=False),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        buf_jsonl = io.StringIO()
        with contextlib.redirect_stdout(buf_jsonl):
            rc_jsonl = ch.main(["--input", str(jsonl_path), "--json"])
        self.assertEqual(rc_jsonl, 0)
        rep_jsonl = json.loads(buf_jsonl.getvalue())
        self.assertEqual(rep_jsonl["summary"]["datasets_checked"], 2)

        # 8. Plain-text output mode (without --json) also exits cleanly.
        proc_text = subprocess.run(
            [sys.executable, str(cli_script), "--input", str(clean_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_text.returncode, 0)
        self.assertIn("[OK]", proc_text.stdout)


if __name__ == "__main__":
    unittest.main()
