from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import check_package_closure as closure_gate
from dataset_checks.content_hygiene import check_flow_methodology_and_bilingual
import flow_tool


def _valid_flow_spec() -> dict:
    return {
        "uuid": "88888888-1111-4111-8111-111111111111",
        "version": "01.01.000",
        "flow_type": "Product flow",
        "base_name": {"zh": "热轧非合金型钢", "en": "Hot-rolled non-alloy section steel"},
        "treatment_standards_routes": {"zh": "热轧长材，生产混合", "en": "hot-rolled long products, production mix"},
        "mix_and_location_types": {"zh": "在钢厂", "en": "at steel plant"},
        "cpc_code": "41211",
        "ref_unit": "kg",
        "general_comment": {
            "zh": "用于建筑和工业结构件的热轧非合金型钢产品流。",
            "en": "Hot-rolled non-alloy section steel product flow for structural applications.",
        },
    }


def _defective_flow_f46cd45b_like() -> dict:
    """Reproduce real state=100 Track-A mixed-language / sentinel-timestamp / gap defects."""
    return {
        "flowDataSet": {
            "@xmlns": "http://lca.jrc.it/ILCD/Flow",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "@xmlns:ecn": "http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber",
            "@xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "@version": "1.1",
            "@locations": "../ILCDLocations.xml",
            "@xsi:schemaLocation": "http://lca.jrc.it/ILCD/Flow ../../schemas/ILCD_FlowDataSet.xsd",
            "flowInformation": {
                "dataSetInformation": {
                    "common:UUID": "f46cd45b-b457-41f3-bd08-1ab41bd796e5",
                    "name": {
                        "baseName": [{"@xml:lang": "zh", "#text": "型钢"}],
                        "treatmentStandardsRoutes": [
                            {"@xml:lang": "en", "#text": "production-mix route, hot-rolled long products"}
                        ],
                        "mixAndLocationTypes": [{"@xml:lang": "en", "#text": "at steel plant"}],
                        "flowProperties": [{"@xml:lang": "en", "#text": "Mass basis (kg)"}],
                    },
                    "classificationInformation": {
                        "common:classification": {
                            "@name": "CPC",
                            "common:class": [
                                {"@level": "0", "@classId": "4", "#text": "Metal products, machinery and equipment"},
                                {"@level": "1", "@classId": "41", "#text": "Basic metals"},
                                {"@level": "2", "@classId": "412", "#text": "Products of iron or steel"},
                                {"@level": "3", "@classId": "4121", "#text": "Flat-rolled products of steel, not further worked than hot-rolled"},
                                {"@level": "4", "@classId": "41211", "#text": "Flat-rolled products of non-alloy steel, not further worked than hot-rolled, of a width of 600 mm or more"},
                            ],
                            "common:other": {"tidasimport:conversionGap": "synthetic gap note"},
                        }
                    },
                    "common:generalComment": [
                        {"@xml:lang": "en", "#text": "Legacy structural steel flow."}
                    ],
                },
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "modellingAndValidation": {
                "LCIMethod": {"typeOfDataSet": "Product flow"},
                "complianceDeclarations": {
                    "compliance": {
                        "common:referenceToComplianceSystem": {
                            "@type": "source data set",
                            "@refObjectId": "d92a1a12-2545-49e2-a585-55c259997756",
                            "@version": "20.20.002",
                            "@uri": "../sources/d92a1a12-2545-49e2-a585-55c259997756.xml",
                            "common:shortDescription": [{"@xml:lang": "en", "#text": "ILCD Data Network - compliance (non-extending)"}],
                        },
                        "common:approvalOfOverallCompliance": "Fully compliant",
                    }
                },
            },
            "administrativeInformation": {
                "dataEntryBy": {
                    "common:timeStamp": "1900-01-01T00:00:00.000Z",
                    "common:referenceToDataSetFormat": {
                        "@type": "source data set",
                        "@refObjectId": "a97a0155-0234-4b87-b4ce-a45da52f2a40",
                        "@version": "03.00.003",
                        "@uri": "../sources/a97a0155-0234-4b87-b4ce-a45da52f2a40_03.00.003.xml",
                        "common:shortDescription": [{"@xml:lang": "en", "#text": "ILCD format"}],
                    },
                },
                "publicationAndOwnership": {
                    "common:dataSetVersion": "00.00.002",
                    "common:permanentDataSetURI": "https://lcdn.tiangong.earth/datasetdetail/flow.xhtml?uuid=f46cd45b-b457-41f3-bd08-1ab41bd796e5&version=20.25.001",
                    "common:referenceToOwnershipOfDataSet": {
                        "@type": "contact data set",
                        "@refObjectId": "f4b4c314-8c4c-4c83-968f-5b3c7724f6a8",
                        "@version": "01.00.001",
                        "@uri": "../contacts/f4b4c314-8c4c-4c83-968f-5b3c7724f6a8_01.00.001.xml",
                        "common:shortDescription": [{"@xml:lang": "zh", "#text": "天工LCA数据团队"}],
                    },
                },
            },
            "flowProperties": {
                "flowProperty": {
                    "@dataSetInternalID": "0",
                    "meanValue": "1.0",
                    "referenceToFlowPropertyDataSet": {
                        "@type": "flow property data set",
                        "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
                        "@version": "03.00.003",
                        "@uri": "../flowproperties/93a60a56-a3c8-11da-a746-0800200b9a66_03.00.003.xml",
                        "common:shortDescription": [{"@xml:lang": "en", "#text": "Mass"}],
                    },
                }
            },
        }
    }


def _defective_flow_e64eb06c_like() -> dict:
    """Reproduce fullwidth punctuation in en, TidasFlow common:name/shortName injection, and self-referential precedingVersion."""
    doc = _defective_flow_f46cd45b_like()
    fds = doc["flowDataSet"]
    fi = fds["flowInformation"]
    fi["geography"] = {}
    dsi = fi["dataSetInformation"]
    dsi["common:UUID"] = "e64eb06c-6dc9-45f1-b003-3dc6c44b27e2"
    dsi["common:name"] = []
    dsi["common:shortName"] = []
    dsi["name"] = {
        "baseName": [
            {"@xml:lang": "zh", "#text": "聚乙烯薄膜"},
            {"@xml:lang": "en", "#text": "Polyethylene film"},
        ],
        "treatmentStandardsRoutes": [
            {"@xml:lang": "zh", "#text": "生产混合"},
            {"@xml:lang": "en", "#text": "production mix，at plant"},
        ],
        "mixAndLocationTypes": [
            {"@xml:lang": "zh", "#text": "在工厂"},
            {"@xml:lang": "en", "#text": "at plant"},
        ],
    }
    dsi["common:generalComment"] = [
        {"@xml:lang": "zh", "#text": "聚乙烯薄膜产品流。"},
        {"@xml:lang": "en", "#text": "Polyethylene film product flow."},
    ]
    deb = fds["administrativeInformation"]["dataEntryBy"]
    deb["common:timeStamp"] = "2026-11-29T06:00:00Z"
    pub = fds["administrativeInformation"]["publicationAndOwnership"]
    pub["common:dataSetVersion"] = "01.01.001"
    del pub["common:permanentDataSetURI"]
    pub["common:referenceToPrecedingDataSetVersion"] = {
        "@type": "flow data set",
        "@refObjectId": "e64eb06c-6dc9-45f1-b003-3dc6c44b27e2",
        "@version": "01.01.001",
        "@uri": "../flows/e64eb06c-6dc9-45f1-b003-3dc6c44b27e2_01.01.001.xml",
    }
    return doc


class FlowToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_build_product_and_waste_flow_via_sdk_and_cli_gate(self):
        # Product flow without geography, name.flowProperties, or synonyms
        prod = flow_tool.build_flow_document(_valid_flow_spec())
        rep = prod["validation"]
        self.assertTrue(rep["ok"], rep)
        freport = rep["files"][0]
        self.assertTrue(freport["sdk"]["ok"], freport["sdk"])
        self.assertTrue(freport["cli"]["passed"], freport["cli"])
        self.assertEqual(freport["hygiene_issues"], [])
        self.assertIn("flow-synonyms-recommended", {w["code"] for w in freport["hygiene_warnings"]})

        fds = prod["document"]["flowDataSet"]
        fi = fds["flowInformation"]
        dsi = fi["dataSetInformation"]
        self.assertNotIn("geography", fi)
        self.assertNotIn("flowProperties", dsi["name"])
        self.assertNotIn("common:name", dsi)
        self.assertNotIn("common:shortName", dsi)
        self.assertIn("@xmlns:ecn", fds)
        self.assertIn("@locations", fds)
        self.assertEqual(dsi["classificationInformation"]["common:classification"]["@name"], "CPC")
        pub = fds["administrativeInformation"]["publicationAndOwnership"]
        self.assertEqual(pub["common:dataSetVersion"], "01.01.000")
        self.assertIn("uuid=88888888-1111-4111-8111-111111111111", pub["common:permanentDataSetURI"])

        # Waste flow WITH bilingual synonyms and quantitative name.flowProperties
        waste_spec = {
            "uuid": "99999999-2222-4222-8222-222222222222",
            "version": "01.01.000",
            "flow_type": "Waste flow",
            "base_name": {"zh": "含氟废液", "en": "Fluorine-containing waste liquid"},
            "treatment_standards_routes": {"zh": "待物理化学处理", "en": "for physicochemical treatment"},
            "mix_and_location_types": {"zh": "生产源产生", "en": "from industrial source"},
            "name_flow_properties": {"zh": "氟化物浓度 5 wt%", "en": "fluoride concentration 5 wt%"},
            "synonyms": {"zh": "含氟废水；含氟废酸", "en": "fluorinated waste liquor"},
            "cpc_code": "39990",
            "ref_unit": "kg",
            "general_comment": {
                "zh": "工业含氟废液废物，用于委外物化处理建模。",
                "en": "Industrial fluorine-containing waste liquid for physicochemical treatment modelling.",
            },
        }
        waste = flow_tool.build_flow_document(waste_spec)
        wrep = waste["validation"]
        self.assertTrue(wrep["ok"], wrep)
        wfrep = wrep["files"][0]
        self.assertEqual(wfrep["hygiene_warnings"], [])
        wdsi = waste["document"]["flowDataSet"]["flowInformation"]["dataSetInformation"]
        self.assertIn("flowProperties", wdsi["name"])
        self.assertEqual(wdsi["classificationInformation"]["common:classification"]["@name"], "CPC")

    def test_methodology_rules_flow_properties_synonyms_geography_and_sdk_gaps(self):
        base_doc = flow_tool.build_flow_document(_valid_flow_spec())["document"]

        # 1. Redundant name.flowProperties blocked; quantitative allowed
        redundant_doc = copy.deepcopy(base_doc)
        redundant_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["flowProperties"] = [
            {"@xml:lang": "zh", "#text": "质量计量（kg）"},
            {"@xml:lang": "en", "#text": "Mass basis (kg)"},
        ]
        res_red = check_flow_methodology_and_bilingual(redundant_doc, "redundant.json")
        self.assertIn("redundant-name-flow-properties", {i["code"] for i in res_red["issues"]})

        quant_doc = copy.deepcopy(base_doc)
        quant_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["flowProperties"] = [
            {"@xml:lang": "zh", "#text": "85% 质量分数磷酸"},
            {"@xml:lang": "en", "#text": "85 wt% H3PO4"},
        ]
        res_quant = check_flow_methodology_and_bilingual(quant_doc, "quant.json")
        self.assertEqual(res_quant["issues"], [])

        # 2. common:synonyms warning when absent, blocking when monolingual
        res_no_syn = check_flow_methodology_and_bilingual(base_doc, "nosyn.json")
        self.assertEqual(res_no_syn["issues"], [])
        self.assertIn("flow-synonyms-recommended", {w["code"] for w in res_no_syn["warnings"]})

        mono_syn = copy.deepcopy(base_doc)
        mono_syn["flowDataSet"]["flowInformation"]["dataSetInformation"]["common:synonyms"] = [
            {"@xml:lang": "zh", "#text": "H型钢"}
        ]
        res_mono = check_flow_methodology_and_bilingual(mono_syn, "monosyn.json")
        self.assertIn("flow-synonyms-bilingual-incomplete", {i["code"] for i in res_mono["issues"]})

        # 3. geography.locationOfSupply optional, validated only if present
        for valid_loc in ("CN", ["CN", "GLO"]):
            geo_doc = copy.deepcopy(base_doc)
            geo_doc["flowDataSet"]["flowInformation"]["geography"] = {"locationOfSupply": valid_loc}
            self.assertEqual(check_flow_methodology_and_bilingual(geo_doc, "geo_ok.json")["issues"], [])
        for bad_loc in ("", []):
            bad_geo = copy.deepcopy(base_doc)
            bad_geo["flowDataSet"]["flowInformation"]["geography"] = {"locationOfSupply": bad_loc}
            codes = {i["code"] for i in check_flow_methodology_and_bilingual(bad_geo, "geo_bad.json")["issues"]}
            self.assertIn("invalid-location-of-supply", codes)

        # 4. SDK gate: composeFlowName >= 1000, invalid CAS, invalid Waste flow CPC
        long_doc = copy.deepcopy(base_doc)
        long_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["baseName"][1]["#text"] = "X" * 1005
        long_path = self.root / "long_name.json"
        long_path.write_text(json.dumps(long_doc), encoding="utf-8")

        bad_cas = copy.deepcopy(base_doc)
        bad_cas["flowDataSet"]["flowInformation"]["dataSetInformation"]["CASNumber"] = "7732-18-6"
        cas_path = self.root / "bad_cas.json"
        cas_path.write_text(json.dumps(bad_cas), encoding="utf-8")

        bad_waste = copy.deepcopy(base_doc)
        bad_waste["flowDataSet"]["modellingAndValidation"]["LCIMethod"]["typeOfDataSet"] = "Waste flow"
        bad_waste["flowDataSet"]["flowInformation"]["dataSetInformation"]["classificationInformation"] = {
            "common:classification": {
                "@name": "CPC",
                "common:class": [{"@level": "4", "@classId": "39990", "#text": "Other wastes n.e.c."}],
            }
        }
        waste_path = self.root / "bad_waste.json"
        waste_path.write_text(json.dumps(bad_waste), encoding="utf-8")

        sdk_res = flow_tool.run_sdk_flow_validate([long_path, cas_path, waste_path])
        by_file = {item["file"]: item for item in sdk_res["results"]}
        self.assertIn("composeFlowName", {c["check"] for c in by_file[str(long_path.resolve())]["checks"]})
        self.assertIn("isValidCASNumber", {c["check"] for c in by_file[str(cas_path.resolve())]["checks"]})
        self.assertIn("classificationHierarchy", {c["check"] for c in by_file[str(waste_path.resolve())]["checks"]})

    def test_update_flow_repairs_real_track_a_defects_and_passes_all_gates(self):
        # 1. Repair f46cd45b-like defect via authoring update (version increment 00.00.002 -> 01.01.000 or 01.01.001)
        rep_a = flow_tool.update_flow_document(
            _defective_flow_f46cd45b_like(),
            {
                "version": "01.01.001",
                "preceding_version": "00.00.002",
                "base_name": {"zh": "型钢", "en": "Section steel"},
                "treatment_standards_routes": {
                    "zh": "生产混合路线，热轧长材",
                    "en": "production-mix route, hot-rolled long products",
                },
                "mix_and_location_types": {"zh": "在钢厂", "en": "at steel plant"},
                "clear_name_flow_properties": True,
                "general_comment": {
                    "zh": "按质量基准建模的热轧长材型钢产品流。",
                    "en": "Hot-rolled long-product section steel modelled on a mass basis.",
                },
                "synonyms": {"zh": "结构型钢", "en": "structural steel section"},
            },
            mode="authoring",
        )
        self.assertTrue(rep_a["validation"]["ok"], rep_a["validation"])
        fds_a = rep_a["document"]["flowDataSet"]
        self.assertNotIn("flowProperties", fds_a["flowInformation"]["dataSetInformation"]["name"])
        self.assertNotIn(
            "tidasimport:conversionGap",
            (fds_a["flowInformation"]["dataSetInformation"]["classificationInformation"]["common:classification"].get("common:other") or {}),
        )

        # 2. Repair e64eb06c-like defect via in_place_update mode
        rep_b = flow_tool.update_flow_document(
            _defective_flow_e64eb06c_like(),
            {
                "treatment_standards_routes": {
                    "zh": "生产混合",
                    "en": "production mix, at plant",
                }
            },
            mode="in_place_update",
        )
        self.assertTrue(rep_b["validation"]["ok"], rep_b["validation"])
        dsi_b = rep_b["document"]["flowDataSet"]["flowInformation"]["dataSetInformation"]
        self.assertNotIn("common:name", dsi_b)
        self.assertNotIn("common:shortName", dsi_b)
        self.assertNotIn("geography", rep_b["document"]["flowDataSet"]["flowInformation"])
        pub_b = rep_b["document"]["flowDataSet"]["administrativeInformation"]["publicationAndOwnership"]
        self.assertNotIn("common:referenceToPrecedingDataSetVersion", pub_b)
        self.assertIn("version=01.01.001", pub_b["common:permanentDataSetURI"])

    def test_validate_flow_files_catches_mint_defects_without_geography_false_positive(self):
        mint_like = flow_tool.build_flow_document(_valid_flow_spec())["document"]
        fds = mint_like["flowDataSet"]
        dsi = fds["flowInformation"]["dataSetInformation"]
        dsi["name"]["baseName"] = [
            {"@xml:lang": "zh", "#text": "工业测试流"},
            {"@xml:lang": "en", "#text": "Draft MINT-03SWS-0001 industrial steel flow"},
        ]
        dsi["name"]["flowProperties"] = [
            {"@xml:lang": "zh", "#text": "质量计量（kg）"},
            {"@xml:lang": "en", "#text": "Mass basis (kg)"},
        ]
        dsi["common:generalComment"] = [
            {"@xml:lang": "zh", "#text": "拆分依据：按台账映射生成。"},
            {"@xml:lang": "en", "#text": "Generated industrial steel flow."},
        ]
        del dsi["classificationInformation"]["common:classification"]["@name"]

        p = self.root / "mint_like.json"
        p.write_text(json.dumps(mint_like, ensure_ascii=False, indent=2), encoding="utf-8")
        report = flow_tool.validate_flow_files([p], mode="authoring")
        self.assertFalse(report["ok"])
        codes = {i["code"] for i in report["files"][0]["hygiene_issues"]}
        self.assertIn("redundant-name-flow-properties", codes)
        self.assertIn("flow-classification-missing-name", codes)
        self.assertIn("internal-tracking-tag-leak", codes)
        self.assertNotIn("invalid-location-of-supply", codes)
        self.assertIn("flow-synonyms-recommended", {w["code"] for w in report["files"][0]["hygiene_warnings"]})

    def test_check_package_closure_flow_only_passes_clean_and_blocks_defective(self):
        refs_dir = self.root / "refs"
        refs_dir.mkdir(parents=True)
        cat = refs_dir / "catalog.csv"
        cat.write_text(
            "canonical_flow_id,final_flow_key,closure_status,locked_ref_unit,name_zh_clean,name_en_clean\n",
            encoding="utf-8",
        )
        pkg = self.root / "pkg"
        pkg.mkdir(parents=True)

        clean_flow = flow_tool.build_flow_document(_valid_flow_spec())["document"]
        flow_file = pkg / "flow_clean.json"
        flow_file.write_text(json.dumps(clean_flow, ensure_ascii=False), encoding="utf-8")

        rep_ok = closure_gate.check_package_closure(pkg, catalog_path=cat, flow_only=True)
        self.assertTrue(rep_ok["ok"], rep_ok["issues"])
        self.assertEqual(rep_ok["verification_kind"], "flow")
        self.assertIn("flow-synonyms-recommended", {w["code"] for w in rep_ok["warnings"]})

        bad_flow = copy.deepcopy(clean_flow)
        bad_flow["flowDataSet"]["flowInformation"]["dataSetInformation"]["name"]["flowProperties"] = [
            {"@xml:lang": "zh", "#text": "质量计量（kg）"},
            {"@xml:lang": "en", "#text": "Mass basis (kg)"},
        ]
        flow_file.write_text(json.dumps(bad_flow, ensure_ascii=False), encoding="utf-8")
        rep_bad = closure_gate.check_package_closure(pkg, catalog_path=cat, flow_only=True)
        self.assertFalse(rep_bad["ok"])
        self.assertIn("redundant-name-flow-properties", {i["code"] for i in rep_bad["issues"]})

    def test_check_flow_redlines_uses_bundled_ef31_gzip_and_guardrails(self):
        base_doc = flow_tool.build_flow_document(_valid_flow_spec())["document"]
        self.assertEqual(flow_tool.check_flow_redlines(base_doc, "clean.json", root=ROOT), [])

        ef31_doc = copy.deepcopy(base_doc)
        ef31_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["common:UUID"] = (
            "fe0acd60-3ddc-11dd-ac4b-0050c2490048"
        )
        ef_issues = flow_tool.check_flow_redlines(ef31_doc, "ef31.json", root=ROOT)
        self.assertEqual([i["code"] for i in ef_issues], ["ef31-protected-mutation"])

        waste_doc = copy.deepcopy(base_doc)
        waste_doc["flowDataSet"]["flowInformation"]["dataSetInformation"]["common:UUID"] = (
            "31fba8ef-0000-0000-0000-000000000000"
        )
        waste_issues = flow_tool.check_flow_redlines(waste_doc, "waste.json", root=ROOT)
        self.assertEqual([i["code"] for i in waste_issues], ["banned-generic-waste-sink"])


if __name__ == "__main__":
    unittest.main()
