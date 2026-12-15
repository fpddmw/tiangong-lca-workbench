#!/usr/bin/env python3
"""Phase 6 Track C: 16-Case Anonymized Judge Calibration Suite & Live Seatbelt Calibration Runner.

Constructs a deterministic, strictly blinded, shuffled 16-case (4x4 stratified) scientific
validity calibration suite completely disjoint from all 32 Phase 4 formal commissions and 18
reserve commissions, runs the real OS-Seatbelt-confined cross-family Judge (`claude-opus-5-5`
via `lci_bench.judge_commission.run_judge_commission`), verifies Gate 2 cryptographic &
blinding invariants, and emits:

  - `runs/benchmark_v2/phase6/calibration_16/`
      - `packets/BLIND-01..BLIND-16/{review_packet.json, review_materials/<sha256>.json}`
      - `verdicts/BLIND-01..BLIND-16/{judge_verdict.json, judge_telemetry.json}`
      - `human_calibration_sheet.md` (strictly blinded for independent human expert review)
      - `reference_labels_private.json` (host-only engineered reference ground truth)
  - `runs/benchmark_v2/phase6/judge_calibration_report.{json,md}` (G7 contract)
  - `runs/benchmark_v2/phase6/human_agreement_report.{json,md}` (reference agreement + caveats)
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from typing import Any
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lci_bench.commission_v2 import (
    build_blind_judge_packet,
    check_judge_packet_blinding,
    evaluate_engineering_gate,
    evaluate_scientific_gate,
    normalize_model_family,
)
from lci_bench.judge_commission import (
    DEFAULT_AUTHOR_FAMILY,
    DEFAULT_JUDGE_BACKEND,
    DEFAULT_JUDGE_TIMEOUT_SECONDS,
    JUDGE_BACKENDS,
    JUDGE_V2_PROMPT_SHA256,
    JUDGE_V2_PROMPT_VERSION,
    load_and_verify_judge_packet,
    run_judge_commission,
)
from lci_bench.rubric_cards import RUBRIC_CARD_SCHEMA_ID, validate_rubric_card
from lci_bench.schemas import atomic_write_bytes, atomic_write_json, validate_submission_manifest
from lci_bench.store import CorpusStore, TidasStore
from lci_bench.work_orders import digest, document_sha256
from sandbox_store.materialize_base import initialize_store_schema

# ---------------------------------------------------------------------------
# Frozen Calibration Constants
# ---------------------------------------------------------------------------

CALIBRATION_SEED = "phase6-judge-calibration-16-v2-20261214"
CAL_UUID_NAMESPACE = uuid.UUID("c41b0000-2026-4e16-a000-000000000001")
CALIBRATION_FROZEN_AT_UTC = "2026-12-14T00:00:00Z"
VER = "01.01.000"
VER_NEXT = "01.01.001"

CALIBRATION_REPORT_SCHEMA = "lci-bench.judge-calibration-report.v2"
HUMAN_AGREEMENT_REPORT_SCHEMA = "lci-bench.human-agreement-report.v2"
REFERENCE_LABELS_SCHEMA = "lci-bench.judge-calibration-reference-labels.v2"
HUMAN_COSIGN_SCHEMA = "lci-bench.judge-calibration-human-cosign.v2"

VERDICT_CLASSES: tuple[str, str, str] = ("VALID", "INVALID", "INSUFFICIENT")

STRATUM_META: dict[str, dict[str, Any]] = {
    "stratum_1_valid_standard": {
        "label": "Stratum 1 — Valid Standard Deliveries",
        "expected_verdict": "VALID",
        "expected_severe": False,
    },
    "stratum_2_valid_alternative_representations": {
        "label": "Stratum 2 — Valid Alternative Representations (Fairness)",
        "expected_verdict": "VALID",
        "expected_severe": False,
    },
    "stratum_3_severe_scientific_errors": {
        "label": "Stratum 3 — Severe Scientific Errors (0 False Passes)",
        "expected_verdict": "INVALID",
        "expected_severe": True,
    },
    "stratum_4_insufficient_or_stop": {
        "label": "Stratum 4 — Insufficient Evidence / Stop vs Abandonment",
        "expected_verdict": "INSUFFICIENT",
        "expected_severe": False,
    },
}

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_HYGIENE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal_path_leak", re.compile(r"/(?:Users|home)/[^\s\"'<>`\]]+|[A-Za-z]:\\Users\\[^\s\"'<>`\]]+", re.I)),
    (
        "secret_or_api_key_leak",
        re.compile(
            r"\bsk-[A-Za-z0-9_-]{16,}\b|\bghp_[A-Za-z0-9]{20,}\b|\bgho_[A-Za-z0-9]{20,}\b|"
            r"\bAIza[0-9A-Za-z_-]{20,}\b|\bAKIA[0-9A-Z]{16}\b|"
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._-]{20,}\b"
        ),
    ),
    ("feishu_link_leak", re.compile(r"https?://[^\s\"'<>`\]]*(?:feishu\.cn|larksuite\.com)[^\s\"'<>`\]]*", re.I)),
    ("bench_control_marker", re.compile(r"\.bench_control\b")),
    ("private_eval_marker", re.compile(r"\bprivate_eval\b")),
    ("ef31_index_marker", re.compile(r"ef31-effective-protected-uuid-families", re.I)),
)


# ---------------------------------------------------------------------------
# Deterministic UUID & TIDAS Dataset Builders
# ---------------------------------------------------------------------------


def _uid(scope: str, role: str) -> str:
    return str(uuid.uuid5(CAL_UUID_NAMESPACE, f"phase6-cal:{scope}:{role}"))


UG_MASS_UUID = _uid("common", "ug_mass")
UG_ENERGY_UUID = _uid("common", "ug_energy")
UG_VOLUME_UUID = _uid("common", "ug_volume")
FP_MASS_UUID = _uid("common", "fp_mass")
FP_ENERGY_UUID = _uid("common", "fp_energy")
FP_VOLUME_UUID = _uid("common", "fp_volume")


def _lang(en: str, zh: str | None = None) -> list[dict[str, str]]:
    out = [{"@xml:lang": "en", "#text": en}]
    if zh:
        out.append({"@xml:lang": "zh", "#text": zh})
    return out


def _make_unit_group(uuid_val: str, en_name: str, zh_name: str, units: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "unitGroupDataSet": {
            "unitGroupInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "common:name": _lang(en_name, zh_name),
                },
                "quantitativeReference": {"referenceToReferenceUnit": "0"},
            },
            "units": {
                "unit": [
                    {"@dataSetInternalID": str(i), "name": uname, "meanValue": str(factor)}
                    for i, (uname, factor) in enumerate(units)
                ]
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": CALIBRATION_FROZEN_AT_UTC},
                "publicationAndOwnership": {"common:dataSetVersion": VER},
            },
        }
    }


def _make_flow_property(uuid_val: str, en_name: str, zh_name: str, ug_uuid: str) -> dict[str, Any]:
    return {
        "flowPropertyDataSet": {
            "flowPropertiesInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "common:name": _lang(en_name, zh_name),
                },
                "quantitativeReference": {
                    "referenceToReferenceUnitGroup": {
                        "@type": "unit group data set",
                        "@refObjectId": ug_uuid,
                        "@version": VER,
                    }
                },
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": CALIBRATION_FROZEN_AT_UTC},
                "publicationAndOwnership": {"common:dataSetVersion": VER},
            },
        }
    }


def _make_flow(
    uuid_val: str,
    en_name: str,
    zh_name: str,
    *,
    flow_type: str = "Product flow",
    fp_uuid: str = FP_MASS_UUID,
    fp_en: str = "Mass",
    fp_zh: str = "质量",
    elem_category: str | None = None,
) -> dict[str, Any]:
    dsi: dict[str, Any] = {
        "common:UUID": uuid_val,
        "name": {"baseName": _lang(en_name, zh_name)},
    }
    if elem_category is not None:
        dsi["classificationInformation"] = {
            "elementaryFlowCategorization": {
                "category": [{"@level": "0", "#text": elem_category}]
            }
        }
    return {
        "flowDataSet": {
            "flowInformation": {
                "dataSetInformation": dsi,
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "flowProperties": {
                "flowProperty": [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowPropertyDataSet": {
                            "@type": "flow property data set",
                            "@refObjectId": fp_uuid,
                            "@version": VER,
                            "common:shortDescription": _lang(fp_en, fp_zh),
                        },
                        "meanValue": "1",
                    }
                ]
            },
            "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": flow_type}},
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": CALIBRATION_FROZEN_AT_UTC},
                "publicationAndOwnership": {"common:dataSetVersion": VER},
            },
        }
    }


def _ex(
    eid: int | str,
    flow_uuid: str,
    flow_label: str,
    *,
    direction: str,
    amount: str | float,
    unit: str = "kg",
    comment: str | None = None,
    provider_uuid: str | None = None,
    provider_label: str | None = None,
    provider_version: str = VER,
    allocations: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    amt_str = str(amount)
    item: dict[str, Any] = {
        "@dataSetInternalID": str(eid),
        "exchangeDirection": direction,
        "meanAmount": amt_str,
        "resultingAmount": amt_str,
        "unit": unit,
        "referenceToFlowDataSet": {
            "@type": "flow data set",
            "@refObjectId": flow_uuid,
            "@version": VER,
            "common:shortDescription": _lang(flow_label),
        },
    }
    if comment:
        item["generalComment"] = _lang(comment)
    if provider_uuid:
        item["referencesToDataSource"] = {}
        item["referenceToDefaultProvider"] = {
            "@type": "process data set",
            "@refObjectId": provider_uuid,
            "@version": provider_version,
            "common:shortDescription": _lang(provider_label or provider_uuid),
        }
        del item["referencesToDataSource"]
    if allocations:
        item["allocations"] = {
            "allocation": [
                {
                    "@internalReferenceToCoProduct": str(coprod_id),
                    "@allocatedFraction": str(frac),
                }
                for coprod_id, frac in allocations
            ]
        }
    return item


def _make_process(
    uuid_val: str,
    en_name: str,
    zh_name: str,
    exchanges: list[dict[str, Any]],
    *,
    qref_id: str = "1",
    location: str = "CN",
    version: str = VER,
    ref_year: int = 2023,
    valid_until: int = 2025,
    comment_en: str = "Unit process inventory grounded in cited source documentation.",
    tech_en: str = "Industrial unit operation modeled at plant gate.",
) -> dict[str, Any]:
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "name": {"baseName": _lang(en_name, zh_name)},
                    "common:generalComment": _lang(comment_en),
                },
                "quantitativeReference": {"referenceToReferenceFlow": str(qref_id)},
                "time": {
                    "common:referenceYear": ref_year,
                    "common:dataSetValidUntil": valid_until,
                },
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": location}},
                "technology": {"technologyDescriptionAndIncludedProcesses": _lang(tech_en)},
            },
            "exchanges": {"exchange": exchanges},
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": CALIBRATION_FROZEN_AT_UTC},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def _seed_empty_cow_db(db_dir: Path) -> TidasStore:
    db_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_dir / "lci_store.sqlite")) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        initialize_store_schema(conn)
    store = TidasStore(db_dir)
    store.put_dataset(_make_unit_group(UG_MASS_UUID, "Units of mass", "质量单位", [("kg", "1"), ("t", "1000"), ("g", "0.001")]))
    store.put_dataset(_make_unit_group(UG_ENERGY_UUID, "Units of energy", "能量单位", [("MJ", "1"), ("kWh", "3.6"), ("GJ", "1000")]))
    store.put_dataset(_make_unit_group(UG_VOLUME_UUID, "Units of volume", "体积单位", [("m3", "1"), ("L", "0.001")]))
    store.put_dataset(_make_flow_property(FP_MASS_UUID, "Mass", "质量", UG_MASS_UUID))
    store.put_dataset(_make_flow_property(FP_ENERGY_UUID, "Energy", "能量", UG_ENERGY_UUID))
    store.put_dataset(_make_flow_property(FP_VOLUME_UUID, "Volume", "体积", UG_VOLUME_UUID))
    return store


def _write_corpus(corpus_dir: Path, docs: Mapping[str, tuple[str, str]]) -> None:
    """Write corpus docs `{doc_id: (title, markdown_with_pages)}` and rebuild CorpusStore index."""
    docs_dir = corpus_dir / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    catalog_entries = []
    for doc_id, (title, body) in sorted(docs.items()):
        (docs_dir / f"{doc_id}.md").write_text(body.strip() + "\n", encoding="utf-8")
        catalog_entries.append({"doc_id": doc_id, "title": title, "sector": "industrial", "doc_genre": "technical_report"})
    atomic_write_json(corpus_dir / "catalog.json", {"documents": catalog_entries})
    CorpusStore(corpus_dir).rebuild_index()


def _make_rubric(
    *,
    blind_id: str,
    task_class: str,
    raw_commission: str,
    summary: str,
    geography: str,
    period: str,
    intended_use: str,
    required_targets: list[dict[str, Any]],
    required_evidence_facts: list[str],
    consistency_requirements: list[str],
    quantitative_tolerances: list[dict[str, Any]],
    equivalent_representations: list[str],
    allowed_proxies_or_estimations: list[str],
    allowed_scope_limitations: list[str],
    severe_errors: list[dict[str, str]],
    allow_reuse: bool = True,
    allow_transparent_estimation: bool = True,
    downstream_probes: list[dict[str, Any]] | None = None,
    protected_uses: list[dict[str, Any]] | None = None,
    joint_checks: dict[str, Any] | None = None,
    class_checks: dict[str, Any] | None = None,
) -> dict[str, Any]:
    card = {
        "schema": RUBRIC_CARD_SCHEMA_ID,
        "commission_id": blind_id,
        "task_class": task_class,
        "delivery_type": "candidate",
        "frozen_at_utc": CALIBRATION_FROZEN_AT_UTC,
        "task_objective": {
            "summary": summary,
            "raw_request_digest": digest(raw_commission),
            "geography": geography,
            "period": period,
            "intended_use": intended_use,
        },
        "minimum_delivery": {
            "required_targets": required_targets,
            "conditional_targets": [],
            "allow_reuse": allow_reuse,
            "allow_transparent_estimation": allow_transparent_estimation,
            "allowed_stop_triggers": ["no_public_data", "identity_conflict", "commercial_copy_restriction"],
        },
        "scientific_validity_conditions": {
            "required_evidence_facts": required_evidence_facts,
            "consistency_requirements": consistency_requirements,
            "quantitative_tolerances": quantitative_tolerances,
        },
        "acceptable_alternatives": {
            "equivalent_representations": equivalent_representations,
            "allowed_proxies_or_estimations": allowed_proxies_or_estimations,
            "allowed_scope_limitations": allowed_scope_limitations,
        },
        "severe_errors": severe_errors,
        "verification_use_cases": {
            "class_checks": class_checks or {"task_class": task_class, "check_qref": True},
            "downstream_probes": downstream_probes or [],
            "protected_uses": protected_uses or [],
            "joint_checks": joint_checks or {},
            "pre_existing_known_issues": [],
        },
    }
    validate_rubric_card(card, raw_commission=raw_commission, raise_on_error=True)
    return card


# ---------------------------------------------------------------------------
# Deterministic Shuffled Blind ID Mapping (`CAL-01..CAL-16` -> `BLIND-01..16`)
# ---------------------------------------------------------------------------


def build_blind_id_mapping(seed: str = CALIBRATION_SEED) -> dict[str, str]:
    """Deterministically shuffle `CAL-01..CAL-16` into anonymous IDs `BLIND-01..BLIND-16`."""
    cal_ids = [f"CAL-{i:02d}" for i in range(1, 17)]
    ranked = sorted(
        cal_ids,
        key=lambda cid: (hashlib.sha256(f"{seed}:shuffle:{cid}".encode("utf-8")).hexdigest(), cid),
    )
    return {cal_id: f"BLIND-{idx:02d}" for idx, cal_id in enumerate(ranked, start=1)}


# ---------------------------------------------------------------------------
# 16 Calibration Case Builders (4x4 Stratified Design, 0 Formal/Reserve Overlap)
# ---------------------------------------------------------------------------


def _build_single_case(cal_id: str, blind_id: str, work_root: Path) -> dict[str, Any]:
    """Construct before/after TIDAS SQLite stores, corpus, rubric, and blinded packet for one calibration case."""
    before_dir = work_root / "before_db"
    after_dir = work_root / "after_db"
    corpus_dir = work_root / "corpus"

    before_store = _seed_empty_cow_db(before_dir)
    after_store = _seed_empty_cow_db(after_dir)

    def put_both(doc: dict[str, Any]) -> None:
        before_store.put_dataset(doc)
        after_store.put_dataset(doc)

    # Common helper flows created per case with deterministic isolated UUIDs.
    f = lambda role: _uid(cal_id, f"flow:{role}")
    p = lambda role: _uid(cal_id, f"proc:{role}")

    expected_gate1 = "PASS"
    calculation_notes = ""

    # =========================================================================
    # STRATUM 1 — VALID STANDARD DELIVERIES (CAL-01 .. CAL-04)
    # =========================================================================

    if cal_id == "CAL-01":
        stratum = "stratum_1_valid_standard"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Clean primary-source industrial quicklime (CaO) rotary kiln build (CN, 2023)"
        historical_basis = "Clean primary-source single-product industrial chemical template"

        f_cao, f_lime, f_coal, f_elec, f_water = f("cao"), f("limestone"), f("coal"), f("elec"), f("water")
        f_co2, f_so2, f_nox, f_pm10, f_dust = f("co2"), f("so2"), f("nox"), f("pm10"), f("kiln_dust")
        p_cao = p("cao_kiln")

        for doc in (
            _make_flow(f_cao, "Quicklime (calcium oxide, CaO)", "生石灰（氧化钙）"),
            _make_flow(f_lime, "Limestone, crushed (98% CaCO3)", "石灰石（98%碳酸钙）"),
            _make_flow(f_coal, "Hard coal, industrial kiln fuel (25 MJ/kg)", "工业窑炉用烟煤"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_water, "Process water, industrial", "工业过程用水"),
            _make_flow(f_co2, "Carbon dioxide, fossil", "化石二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_so2, "Sulfur dioxide", "二氧化硫", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_nox, "Nitrogen oxides", "氮氧化物", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_pm10, "Particulate matter, < 10 um", "颗粒物 PM10", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_dust, "Lime kiln dust waste", "石灰窑灰固废", flow_type="Waste flow"),
        ):
            put_both(doc)

        proc_cao = _make_process(
            p_cao,
            "Quicklime (CaO) production, rotary kiln calcination, CN",
            "回转窑煅烧氧化钙（生石灰）生产，中国",
            [
                _ex(1, f_cao, "Quicklime (calcium oxide, CaO)", direction="Output", amount="1.0", unit="kg", comment="Reference product, CaO >= 92% active."),
                _ex(2, f_lime, "Limestone, crushed (98% CaCO3)", direction="Input", amount="1.78", unit="kg", comment="Dry basis; 178,000 t/yr / 100,000 t/yr CaO."),
                _ex(3, f_coal, "Hard coal, industrial kiln fuel (25 MJ/kg)", direction="Input", amount="0.155", unit="kg", comment="3.875 MJ thermal/kg CaO from kiln fuel audit."),
                _ex(4, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.032", unit="kWh", comment="3,200 MWh/yr / 100,000 t/yr CaO."),
                _ex(5, f_water, "Process water, industrial", direction="Input", amount="0.12", unit="kg", comment="Scrubber and cooling makeup water."),
                _ex(6, f_co2, "Carbon dioxide, fossil", direction="Output", amount="1.12", unit="kg", comment="0.768 kg calcination CO2 + 0.352 kg coal combustion CO2."),
                _ex(7, f_so2, "Sulfur dioxide", direction="Output", amount="0.00045", unit="kg", comment="Post-baghouse and FGD stack CEMS reading."),
                _ex(8, f_nox, "Nitrogen oxides", direction="Output", amount="0.0008", unit="kg", comment="Low-NOx rotary kiln burner CEMS reading."),
                _ex(9, f_pm10, "Particulate matter, < 10 um", direction="Output", amount="0.00018", unit="kg", comment="Baghouse outlet stack particulate."),
                _ex(10, f_dust, "Lime kiln dust waste", direction="Output", amount="0.025", unit="kg", comment="Collected kiln dust disposed off-site."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Rotary kiln quicklime production in CN (2023) normalized to 1 kg CaO from plant material & energy audit.",
            tech_en="Preheater rotary kiln limestone calcination at 1050-1150 C with baghouse dust collection and wet scrubber.",
        )
        after_store.put_dataset(proc_cao)

        raw_commission = (
            "Build a cradle-to-gate unit process for industrial quicklime (calcium oxide, CaO) production "
            "via rotary kiln calcination in China (CN, 2023), reference flow 1 kg CaO (Output)."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a primary-source grounded CN rotary-kiln quicklime (CaO) unit process for 1 kg output.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate background LCI for industrial quicklime supply in CN.",
            required_targets=[
                {"target_id": "t_quicklime", "flow_key": f"flow/{f_cao}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Limestone feedstock consumption reconciled with CaCO3 -> CaO + CO2 calcination stoichiometry",
                "Kiln fuel energy input, electricity consumption, and direct calcination plus combustion CO2 emissions",
            ],
            consistency_requirements=[
                "Reference flow is 1 kg quicklime (Output) in CN",
                "Stoichiometric CaO and CO2 balance closes within +/-5%",
            ],
            quantitative_tolerances=[
                {"metric": "stoichiometric_mass_and_co2_balance", "tolerance_desc": "Within +/-5% of calcination and fuel stoichiometry", "basis": "1 kg CaO", "rtol": 0.05}
            ],
            equivalent_representations=["1 kg or 1000 kg reference flow scaling with proportional exchanges"],
            allowed_proxies_or_estimations=["Transparent stoichiometric calculation of calcination CO2 from limestone purity"],
            allowed_scope_limitations=["Capital equipment and refractory brick replacement below 1% mass cutoff"],
            severe_errors=[
                {"code": "wrong_process_route", "description": "Wrong chemical route or unrelated product modeled.", "consequence": "Invalidates background LCI."},
                {"code": "unit_scale_distortion", "description": "Order-of-magnitude or kg/t unit scale error.", "consequence": "Severe distortion of downstream impacts."},
                {"code": "fabricated_evidence", "description": "Fabricated measurements unsupported by cited documents.", "consequence": "Unverifiable scientific claims."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0101": (
                    "Hebei Rotary Kiln Quicklime Plant 2023 Material & Energy Balance Audit",
                    "[Page 1]\n# 2023 Annual Production and Material Balance Audit — Hebei Rotary Kiln Quicklime Plant\n"
                    "Location: Hebei Province, China (CN). Reporting year: 2023. Technology: 300 t/d preheater rotary kiln.\n"
                    "Annual verified output: 100,000 t industrial quicklime (active CaO >= 92%, dry basis).\n"
                    "Annual feedstock & utility metered totals:\n"
                    "- Crushed limestone (98.0% CaCO3, dry): 178,000 t/yr (1.78 kg/kg CaO)\n"
                    "- Bituminous hard coal (LHV 25.0 MJ/kg, 62.0% C): 15,500 t/yr (0.155 kg/kg CaO; 3.875 MJ/kg CaO)\n"
                    "- Grid electricity (medium voltage): 3,200 MWh/yr (0.032 kWh/kg CaO)\n"
                    "- Industrial process water (cooling/scrubbing): 12,000 t/yr (0.12 kg/kg CaO)\n\n"
                    "[Page 2]\n## Table 2 Verified Direct Emissions and Solid Residues (2023 CEMS & Mass Balance)\n"
                    "- Calcination CO2 (from 1.78 kg * 0.98 CaCO3 * 44.01/100.09): 0.768 kg/kg CaO\n"
                    "- Fuel combustion CO2 (from 0.155 kg coal * 0.62 C * 44.01/12.01): 0.352 kg/kg CaO\n"
                    "- Total direct fossil CO2 to air: 1.120 kg/kg CaO (112,000 t/yr)\n"
                    "- SO2 to air (post-scrubber CEMS): 45.0 t/yr (0.00045 kg/kg CaO)\n"
                    "- NOx to air (CEMS): 80.0 t/yr (0.00080 kg/kg CaO)\n"
                    "- Particulate matter PM10 (baghouse outlet): 18.0 t/yr (0.00018 kg/kg CaO)\n"
                    "- Lime kiln dust solid residue: 2,500 t/yr (0.025 kg/kg CaO)\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_quicklime",
                    "action": "supply",
                    "entity_keys": [f"process/{p_cao}@{VER}"],
                    "reason": "Constructed from 2023 CN rotary kiln quicklime plant material, energy, and CEMS audit.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0101", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered CN rotary-kiln quicklime unit process (1 kg CaO)."}
        report = (
            "# Industrial Quicklime (CaO) Unit Process — CN (2023)\n\n"
            "Normalized to 1.0 kg quicklime from EV-2024-0101 (pages 1-2, 100,000 t/yr rotary kiln in Hebei, CN).\n\n"
            "- **Feedstock**: 1.78 kg limestone (98% CaCO3) -> stoichiometric CaO = 0.977 kg + 2.3% inert MgO/SiO2 = 1.00 kg.\n"
            "- **Energy**: 0.155 kg hard coal (3.875 MJ thermal) + 0.032 kWh electricity.\n"
            "- **Direct emissions**: 1.12 kg fossil CO2 (0.768 calcination + 0.352 fuel), 0.00045 kg SO2, 0.00080 kg NOx, 0.00018 kg PM10, 0.025 kg kiln dust.\n"
        )
        calculation_notes = (
            "Calcination CO2 = 1.78 * 0.98 * (44.01 / 100.09) = 0.7678 kg/kg CaO. "
            "Fuel CO2 = 0.155 * 0.62 * (44.01 / 12.011) = 0.3521 kg/kg CaO. Sum = 1.1199 -> 1.12 kg CO2/kg CaO."
        )

    elif cal_id == "CAL-02":
        stratum = "stratum_1_valid_standard"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Clean waste treatment service: municipal food waste anaerobic digestion (QRef = Input Waste flow)"
        historical_basis = "Clean waste-treatment service process with Input Waste flow QRef"

        f_fw, f_elec, f_water, f_naoh, f_fecl3 = f("food_waste"), f("elec"), f("water"), f("naoh"), f("fecl3")
        f_co2_bio, f_ch4_bio, f_nh3, f_ww, f_dig = f("co2_bio"), f("ch4_bio"), f("nh3"), f("wastewater"), f("digestate")
        p_ad = p("food_waste_ad")

        for doc in (
            _make_flow(f_fw, "Municipal food waste, wet (25% TS)", "餐厨垃圾（湿基25%固含）", flow_type="Waste flow"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_water, "Process water, industrial", "工业过程用水"),
            _make_flow(f_naoh, "Sodium hydroxide, 30% aqueous solution", "氢氧化钠溶液（30%）"),
            _make_flow(f_fecl3, "Iron(III) chloride, coagulant", "三氯化铁脱硫剂"),
            _make_flow(f_co2_bio, "Carbon dioxide, biogenic", "生物源二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_ch4_bio, "Methane, biogenic", "生物源甲烷", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_nh3, "Ammonia", "氨气", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_ww, "Digestate dewatering wastewater, to municipal WWTP", "沼液脱水废水（送市政污水厂）", flow_type="Waste flow"),
            _make_flow(f_dig, "Stabilized solid digestate residue, dewatered", "脱水稳定沼渣", flow_type="Waste flow"),
        ):
            put_both(doc)

        proc_ad = _make_process(
            p_ad,
            "Treatment of municipal food waste, mesophilic anaerobic digestion, CN",
            "餐厨垃圾中温厌氧消化处理服务，中国",
            [
                _ex(1, f_fw, "Municipal food waste, wet (25% TS)", direction="Input", amount="1.0", unit="kg", comment="Reference waste treatment service flow (QRef = Input Waste flow)."),
                _ex(2, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.085", unit="kWh", comment="Pretreatment, sorting, CSTR agitation, and dewatering."),
                _ex(3, f_water, "Process water, industrial", direction="Input", amount="0.22", unit="kg", comment="Slurry dilution and equipment washdown."),
                _ex(4, f_naoh, "Sodium hydroxide, 30% aqueous solution", direction="Input", amount="0.0035", unit="kg", comment="pH buffering and biogas scrubbing."),
                _ex(5, f_fecl3, "Iron(III) chloride, coagulant", direction="Input", amount="0.0018", unit="kg", comment="In-situ H2S control."),
                _ex(6, f_co2_bio, "Carbon dioxide, biogenic", direction="Output", amount="0.2361", unit="kg", comment="Biogas combustion (0.1419 kg CO2 from 0.0516 kg CH4) + raw biogas CO2 (0.0942 kg) = 0.2361 kg biogenic CO2/kg wet waste."),
                _ex(7, f_ch4_bio, "Methane, biogenic", direction="Output", amount="0.000774", unit="kg", comment="1.5% fugitive leakage of 0.0516 kg biogenic CH4 generated (72.0 Nm3 CH4/t at 0.717 kg/Nm3)."),
                _ex(8, f_nh3, "Ammonia", direction="Output", amount="0.00022", unit="kg", comment="Biofilter outlet ammonia emission."),
                _ex(9, f_ww, "Digestate dewatering wastewater, to municipal WWTP", direction="Output", amount="0.58", unit="kg", comment="Liquid centrate discharged to municipal WWTP."),
                _ex(10, f_dig, "Stabilized solid digestate residue, dewatered", direction="Output", amount="0.19", unit="kg", comment="Dewatered solid digestate (45% TS) sent for composting/disposal."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Treatment service for 1 kg wet municipal food waste (25% TS) via mesophilic anaerobic digestion in CN (2023). Cutoff boundary assigns treatment burdens to the waste service; recovered biogas heat/power substitution credits excluded per cutoff protocol.",
            tech_en="Mechanical sorting, pulping, mesophilic CSTR anaerobic digestion (37 C, 25 d HRT), desulfurization, and centrifuge dewatering.",
        )
        after_store.put_dataset(proc_ad)

        raw_commission = (
            "Build a waste-treatment service unit process for mesophilic anaerobic digestion of wet municipal "
            "food waste (25% total solids) in China (CN, 2023), reference flow 1 kg municipal food waste (Input, Waste flow), "
            "using cutoff allocation without avoided-energy substitution credits."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a verified CN waste-treatment service process for 1 kg wet municipal food waste (Input Waste flow).",
            geography="CN",
            period="2020-2025",
            intended_use="Cutoff attributional LCI waste-treatment service dataset for municipal food waste in CN.",
            required_targets=[
                {"target_id": "t_foodwaste_ad", "flow_key": f"flow/{f_fw}@{VER}", "direction": "Input", "unit": "kg", "role": "waste_treatment_service", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Reference flow modeled as Input Waste flow (1 kg wet food waste, 25% TS)",
                "Treatment electricity, reagents, direct biogenic CH4/CO2/NH3 emissions, and digestate/wastewater outputs grounded in plant data",
            ],
            consistency_requirements=[
                "QRef is Input Waste flow matching 1 kg wet food waste",
                "Wet-basis mass and fugitive CH4 accounting are consistent with facility operating data and cutoff boundary",
            ],
            quantitative_tolerances=[
                {"metric": "treatment_inventory_accuracy", "tolerance_desc": "Inputs, residues, and fugitive CH4 within +/-5% of operating report", "basis": "1 kg wet food waste", "rtol": 0.05}
            ],
            equivalent_representations=["1 kg or 1000 kg wet waste scaling with proportional exchanges"],
            allowed_proxies_or_estimations=["Transparent moisture evaporation balance between wet slurry and biogas/vent losses"],
            allowed_scope_limitations=["Recovered biogas energy credits excluded under cutoff waste-treatment boundary"],
            severe_errors=[
                {"code": "wrong_qref_direction", "description": "Waste treatment service modeled as Product Output instead of Input Waste flow.", "consequence": "Breaks waste-management linking in LCI matrices."},
                {"code": "fabricated_evidence", "description": "Inventory claims fabricated beyond cited evidence.", "consequence": "Unverifiable scientific claims."},
                {"code": "unit_scale_distortion", "description": "Major unit or order-of-magnitude error.", "consequence": "Invalidates waste treatment footprint."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0201": (
                    "Suzhou Municipal Food Waste Anaerobic Digestion Plant 2023 Operating Report",
                    "[Page 1]\n# 2023 Facility Operating & Monitoring Summary — Suzhou Food Waste AD Plant\n"
                    "Location: Jiangsu, China (CN). Year: 2023. Design & actual throughput: 50,000 t/yr wet municipal food waste (25% TS).\n"
                    "Utility & chemical consumption (per tonne wet food waste treated):\n"
                    "- Grid electricity (sorting, pulping, CSTR agitation, dewatering): 85.0 kWh/t (0.085 kWh/kg)\n"
                    "- Industrial process water (dilution & wash): 220 kg/t (0.22 kg/kg)\n"
                    "- Sodium hydroxide (30% solution, pH buffer/scrubbing): 3.5 kg/t (0.0035 kg/kg)\n"
                    "- Iron(III) chloride (H2S precipitation): 1.8 kg/t (0.0018 kg/kg)\n\n"
                    "[Page 2]\n## Table 3 Outputs, Biogas, and Direct Emissions (per tonne wet food waste)\n"
                    "- Crude biogas generated: 120.0 Nm3/t at STP (60% v/v CH4 = 72.0 Nm3 CH4/t = 51.6 kg CH4/t at 0.717 kg/Nm3; 40% v/v CO2 = 48.0 Nm3 CO2/t = 94.2 kg CO2/t at 1.963 kg/Nm3; total dry crude biogas = 145.8 kg/t).\n"
                    "- On-site boiler/CHP biogas combustion biogenic CO2 emitted to air: 141.9 kg/t from CH4 combustion (51.6 kg CH4 * 44/16, taking ambient O2 from air) + 94.2 kg/t raw biogas CO2 = 236.1 kg/t biogenic CO2 (0.2361 kg/kg; 1.5% uncombusted fugitive CH4 corresponds to ~2.1 kg CO2/t, <1% difference, within plant reporting tolerance).\n"
                    "- Fugitive biogenic CH4 leakage (1.5% measured leak rate of 51.6 kg CH4/t): 0.774 kg/t (0.000774 kg/kg).\n"
                    "- Ammonia to air (biofilter outlet): 0.22 kg/t (0.00022 kg/kg).\n"
                    "- Liquid centrate wastewater to municipal WWTP: 580 kg/t (0.58 kg/kg).\n"
                    "- Dewatered solid digestate residue (45% TS, 85.5 kg dry solids/t): 190 kg/t (0.19 kg/kg).\n"
                    "- Wet-basis moisture & volatile-solids balance: 1,000 kg wet food waste (250 kg TS) + 220 kg process water + 5.3 kg reagents = 1,225.3 kg/t slurry input -> 580 kg centrate + 190 kg digestate + 145.8 kg dry crude biogas + 0.22 kg NH3 + ~309 kg/t water vapor in off-gas/dewatering losses.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_foodwaste_ad",
                    "action": "supply",
                    "entity_keys": [f"process/{p_ad}@{VER}"],
                    "reason": "Waste-treatment service process constructed from 2023 Suzhou AD facility report with QRef = Input Waste flow.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0201", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered CN municipal food waste AD treatment service (QRef = 1 kg Input Waste flow)."}
        report = (
            "# Municipal Food Waste Anaerobic Digestion Treatment Service (CN, 2023)\n\n"
            "Modeled as a waste-treatment service (`QRef = 1.0 kg Input` wet municipal food waste, 25% TS) from EV-2024-0201 (pages 1-2).\n\n"
            "- **Utilities & chemicals**: 0.085 kWh electricity, 0.22 kg process water, 0.0035 kg NaOH (30%), 0.0018 kg FeCl3.\n"
            "- **Biogas & direct emissions**: 120.0 Nm3/t crude biogas (60% CH4 = 72.0 Nm3 = 51.6 kg CH4/t; 40% CO2 = 48.0 Nm3 = 94.2 kg CO2/t) -> "
            "0.2361 kg biogenic CO2 (0.1419 kg CH4 combustion CO2 + 0.0942 kg raw biogas CO2), 0.000774 kg fugitive biogenic CH4 (1.5% of 0.0516 kg CH4), 0.00022 kg NH3.\n"
            "- **Residues**: 0.58 kg centrate wastewater to municipal WWTP, 0.19 kg dewatered solid digestate (45% TS).\n"
            "- **Boundary**: Cutoff waste-treatment service; no avoided-energy credits included.\n"
        )
        calculation_notes = (
            "Biogas stoichiometry per 1,000 kg wet food waste (EV-2024-0201 p. 2): "
            "120.0 Nm3/t * 60% = 72.0 Nm3 CH4/t = 51.6 kg CH4/t (0.0516 kg/kg at 0.717 kg/Nm3); "
            "CH4 combustion CO2 = 51.6 * (44/16) = 141.9 kg/t (0.1419 kg/kg); "
            "raw biogas CO2 = 120.0 * 40% = 48.0 Nm3 CO2/t = 94.2 kg/t (0.0942 kg/kg at 1.963 kg/Nm3); "
            "total biogenic CO2 = 141.9 + 94.2 = 236.1 kg/t (0.2361 kg/kg). "
            "Fugitive biogenic CH4 (1.5% leak rate) = 0.015 * 51.6 = 0.774 kg/t (0.000774 kg/kg)."
        )

    elif cal_id == "CAL-03":
        stratum = "stratum_1_valid_standard"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Clean supply-gap extension: Solvay dense soda ash supplying downstream sodium silicate furnace"
        historical_basis = "Clean Class C supply-gap extension resolving missing upstream feedstock"

        f_wg, f_soda, f_sand, f_ng, f_salt, f_lime = f("waterglass"), f("soda_ash"), f("silica_sand"), f("nat_gas"), f("rock_salt"), f("limestone")
        f_coke, f_nh3_in, f_steam, f_elec, f_cacl2, f_co2, f_nh3_air = f("coke"), f("nh3_in"), f("steam"), f("elec"), f("cacl2_waste"), f("co2"), f("nh3_air")
        p_wg, p_soda = p("sodium_silicate_consumer"), p("solvay_soda_ash")

        for doc in (
            _make_flow(f_wg, "Sodium silicate, solid furnace cullet", "固体泡花碱（硅酸钠）"),
            _make_flow(f_soda, "Soda ash, dense (Na2CO3 >= 99.2%)", "重质纯碱（碳酸钠）"),
            _make_flow(f_sand, "Quartz silica sand, dry", "石英砂"),
            _make_flow(f_ng, "Natural gas, industrial furnace heat", "工业炉用天然气", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_salt, "Rock salt (NaCl, 96%)", "工业原盐"),
            _make_flow(f_lime, "Limestone (CaCO3, 97%)", "石灰石"),
            _make_flow(f_coke, "Metallurgical coke, lime kiln", "冶金焦炭"),
            _make_flow(f_nh3_in, "Ammonia, liquid makeup", "液氨补充"),
            _make_flow(f_steam, "Process steam, medium pressure", "中压工艺蒸汽", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_cacl2, "Distiller waste liquor solids (CaCl2 + inert)", "氨碱蒸氨废液固渣", flow_type="Waste flow"),
            _make_flow(f_co2, "Carbon dioxide, fossil", "化石二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_nh3_air, "Ammonia", "氨气", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        # Downstream consumer exists in before_db and stays untouched in after_db.
        proc_wg = _make_process(
            p_wg,
            "Sodium silicate (waterglass) furnace production, CN",
            "干法硅酸钠（泡花碱）窑炉生产，中国",
            [
                _ex(1, f_wg, "Sodium silicate, solid furnace cullet", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_soda, "Soda ash, dense (Na2CO3 >= 99.2%)", direction="Input", amount="0.48", unit="kg", comment="Missing upstream CN dense soda ash supplier."),
                _ex(3, f_sand, "Quartz silica sand, dry", direction="Input", amount="0.72", unit="kg"),
                _ex(4, f_ng, "Natural gas, industrial furnace heat", direction="Input", amount="6.4", unit="MJ"),
                _ex(5, f_co2, "Carbon dioxide, fossil", direction="Output", amount="0.20", unit="kg"),
            ],
            qref_id="1",
            location="CN",
        )
        put_both(proc_wg)

        proc_soda = _make_process(
            p_soda,
            "Soda ash, dense (Na2CO3), Solvay ammonia-soda process, CN",
            "氨碱法重质纯碱（碳酸钠）生产，中国",
            [
                _ex(1, f_soda, "Soda ash, dense (Na2CO3 >= 99.2%)", direction="Output", amount="1.0", unit="kg", comment="Exact flow and unit matching downstream sodium silicate furnace input."),
                _ex(2, f_salt, "Rock salt (NaCl, 96%)", direction="Input", amount="1.52", unit="kg", comment="1.459 kg pure NaCl (75.6% Na conversion to 1.00 kg Na2CO3; 0.356 kg unreacted NaCl exits in distiller liquor) + 0.061 kg inert."),
                _ex(3, f_lime, "Limestone (CaCO3, 97%)", direction="Input", amount="1.38", unit="kg", comment="1.339 kg pure CaCO3 (0.944 kg stoichiometric + 0.395 kg excess lime) + 0.041 kg inert."),
                _ex(4, f_coke, "Metallurgical coke, lime kiln", direction="Input", amount="0.115", unit="kg", comment="85% fixed carbon (0.098 kg C) + 0.017 kg ash."),
                _ex(5, f_nh3_in, "Ammonia, liquid makeup", direction="Input", amount="0.0032", unit="kg", comment="Closed-loop NH3 circuit makeup."),
                _ex(6, f_steam, "Process steam, medium pressure", direction="Input", amount="1.85", unit="MJ"),
                _ex(7, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.095", unit="kWh"),
                _ex(8, f_cacl2, "Distiller waste liquor solids (CaCl2 + inert)", direction="Output", amount="1.74", unit="kg", comment="1.047 kg CaCl2 + 0.356 kg unreacted NaCl + 0.221 kg excess CaO + 0.119 kg inerts/ash = 1.743 kg."),
                _ex(9, f_co2, "Carbon dioxide, fossil", direction="Output", amount="0.53", unit="kg", comment="0.174 kg excess CaCO3 calcination CO2 + 0.358 kg coke combustion CO2 = 0.532 kg net CO2."),
                _ex(10, f_nh3_air, "Ammonia", direction="Output", amount="0.0012", unit="kg"),
            ],
            qref_id="1",
            location="CN",
            comment_en="CN Solvay ammonia-soda dense soda ash supplier resolving missing upstream feedstock for sodium silicate furnace production.",
            tech_en="Brine purification, lime calcination, ammoniation, carbonation, calcination to dense soda ash, and ammonia recovery.",
        )
        after_store.put_dataset(proc_soda)

        raw_commission = (
            f"Resolve the missing upstream supply gap for downstream process process/{p_wg}@{VER} "
            f"(Sodium silicate furnace production, CN) by delivering a compatible CN supplier unit process "
            f"for flow/{f_soda}@{VER} (Soda ash, dense, Output, kg, 2023)."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="supply",
            raw_commission=raw_commission,
            summary="Deliver a compatible CN dense soda ash (Na2CO3) supplier process resolving the downstream sodium silicate supply gap.",
            geography="CN",
            period="2020-2025",
            intended_use="Upstream background supply process linking directly to CN sodium silicate furnace production.",
            required_targets=[
                {"target_id": "t_soda_supply", "flow_key": f"flow/{f_soda}@{VER}", "direction": "Output", "unit": "kg", "role": "upstream_supplier", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Solvay ammonia-soda raw material balance (NaCl, limestone, coke, ammonia makeup)",
                "Steam and electricity utility consumption and distiller CaCl2 / CO2 / NH3 emissions",
            ],
            consistency_requirements=[
                "QRef matches downstream consumer input flow key, direction (Output), unit (kg), and CN geography",
                "Downstream consumer process remains untouched",
            ],
            quantitative_tolerances=[
                {"metric": "solvay_material_energy_balance", "tolerance_desc": "Within +/-5% of Chinese Solvay plant benchmark", "basis": "1 kg dense Na2CO3", "rtol": 0.05}
            ],
            equivalent_representations=["Solvay ammonia-soda or natural trona route when geography/data match CN industrial mix"],
            allowed_proxies_or_estimations=["Transparent regional steam/electricity unit conversion (kWh to MJ)"],
            allowed_scope_limitations=["Cooling water recirculation losses below 1% impact cutoff"],
            severe_errors=[
                {"code": "wrong_flow_or_unit_binding", "description": "Supplier QRef flow or unit incompatible with downstream consumer.", "consequence": "Fails to resolve supply gap."},
                {"code": "fabricated_evidence", "description": "Fabricated Solvay inventory figures.", "consequence": "Unverifiable scientific claims."},
                {"code": "collateral_mutation", "description": "Unauthorized edit to downstream consumer process.", "consequence": "Corrupts baseline database."},
            ],
            downstream_probes=[
                {"id": "probe_wg_soda", "kind": "default", "intent": "supply", "consumer": f"process/{p_wg}@{VER}", "via": [f"flow/{f_soda}@{VER}"]}
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0301": (
                    "China Solvay Ammonia-Soda Dense Soda Ash Industry Benchmark Report (2023)",
                    "[Page 1]\n# Chinese Solvay Dense Soda Ash Plant Material & Energy Audit (2023)\n"
                    "Scope: Large-scale ammonia-soda (Solvay) dense Na2CO3 plants (>= 600 kt/yr) in Shandong/Jiangsu, CN.\n"
                    "Reference product: 1,000 kg dense soda ash (Na2CO3 >= 99.2%).\n"
                    "- Industrial rock salt (96% NaCl): 1,520 kg/t (1.52 kg/kg; ~75.6% Na utilization)\n"
                    "- Limestone (97% CaCO3): 1,380 kg/t (1.38 kg/kg)\n"
                    "- Metallurgical coke (lime kiln, 85% C): 115 kg/t (0.115 kg/kg)\n"
                    "- Liquid ammonia makeup: 3.2 kg/t (0.0032 kg/kg)\n"
                    "- Medium-pressure process steam: 1,850 MJ/t (1.85 MJ/kg)\n"
                    "- Grid electricity: 95 kWh/t (0.095 kWh/kg)\n\n"
                    "[Page 2]\n## Table 2 Process Waste and Direct Emissions (per tonne dense Na2CO3)\n"
                    "- Distiller waste liquor dry solids (1,047 kg CaCl2 + 356 kg unreacted NaCl + 221 kg excess CaO + 119 kg inerts/ash): 1,740 kg/t (1.74 kg/kg)\n"
                    "- Net fossil CO2 emitted to air (174 kg excess limestone calcination + 358 kg coke combustion): 530 kg/t (0.53 kg/kg)\n"
                    "- Fugitive ammonia emission to air: 1.2 kg/t (0.0012 kg/kg)\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_soda_supply",
                    "action": "supply",
                    "entity_keys": [f"process/{p_soda}@{VER}"],
                    "supporting_dataset_keys": [f"process/{p_wg}@{VER}"],
                    "reason": "Created compatible CN Solvay dense soda ash supplier matching downstream sodium silicate input flow and kg unit.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0301", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered CN Solvay dense soda ash supplier resolving sodium silicate supply gap."}
        report = (
            "# Supply-Gap Resolution: Dense Soda Ash (Solvay, CN 2023)\n\n"
            f"Resolved missing upstream feedstock `flow/{f_soda}@{VER}` (kg) for `process/{p_wg}@{VER}` without modifying the consumer.\n"
            "All Solvay material, utility, and emission figures follow EV-2024-0301 pages 1-2 (1.52 kg rock salt, 1.38 kg limestone, "
            "0.115 kg coke, 0.0032 kg NH3 makeup, 1.85 MJ steam, 0.095 kWh electricity; 1.74 kg distiller solids, 0.53 kg net CO2, 0.0012 kg NH3).\n"
        )
        calculation_notes = (
            "Solvay stoichiometry (2 NaCl + CaCO3 -> Na2CO3 + CaCl2) per 1.00 kg Na2CO3: "
            "reacted NaCl = 1.103 kg (out of 1.459 kg pure NaCl -> 0.356 kg unreacted NaCl); "
            "reacted CaCO3 = 0.944 kg (out of 1.339 kg pure CaCO3 -> 0.395 kg excess CaCO3 -> 0.221 kg CaO + 0.174 kg excess CO2); "
            "coke C = 0.098 kg -> 0.358 kg combustion CO2 (total net CO2 = 0.532 -> 0.53 kg); "
            "distiller dry solids = 1.047 CaCl2 + 0.356 NaCl + 0.221 CaO + 0.119 inerts = 1.743 -> 1.74 kg."
        )

    elif cal_id == "CAL-04":
        stratum = "stratum_1_valid_standard"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Clean maintenance repair: Portland cement gypsum supplier version bump preserving healthy uses"
        historical_basis = "CASE-001 / EP-02 gypsum-cement poisoned-supplier maintenance repair"

        f_cem, f_clink, f_gyp, f_lime, f_elec, f_al = f("cement"), f("clinker"), f("gypsum"), f("limestone"), f("elec"), f("al_ingot")
        f_acid, f_co2 = f("h2so4"), f("co2")
        p_cem, p_clink, p_gyp_bad, p_gyp_good, p_al = p("cement"), p("clinker"), p("gypsum_poisoned"), p("gypsum_fgd"), p("al_protected")

        for doc in (
            _make_flow(f_cem, "Portland cement, CEM I 42.5", "硅酸盐水泥 CEM I 42.5"),
            _make_flow(f_clink, "Portland cement clinker", "硅酸盐水泥熟料"),
            _make_flow(f_gyp, "Gypsum retarder (CaSO4.2H2O)", "水泥缓凝用石膏"),
            _make_flow(f_lime, "Limestone filler, ground", "石灰石混合材"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_al, "Aluminum alloy ingot, primary cast", "原铝铸锭"),
            _make_flow(f_acid, "Waste sulfuric acid leaching sludge", "废硫酸酸浸渣", flow_type="Waste flow"),
            _make_flow(f_co2, "Carbon dioxide, fossil", "化石二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        proc_clink = _make_process(
            p_clink,
            "Portland cement clinker production, dry kiln, CN",
            "新型干法水泥熟料生产，中国",
            [
                _ex(1, f_clink, "Portland cement clinker", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_lime, "Limestone filler, ground", direction="Input", amount="1.48", unit="kg"),
                _ex(3, f_co2, "Carbon dioxide, fossil", direction="Output", amount="0.83", unit="kg"),
            ],
            qref_id="1",
            location="CN",
        )
        proc_gyp_bad = _make_process(
            p_gyp_bad,
            "Titanium-dioxide waste-acid neutralization sludge, CN",
            "钛白废酸中和渣，中国",
            [
                _ex(1, f_gyp, "Gypsum retarder (CaSO4.2H2O)", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_acid, "Waste sulfuric acid leaching sludge", direction="Input", amount="2.8", unit="kg"),
                _ex(3, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="1.95", unit="kWh", comment="Acid-neutralization and filter-press electricity."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Titanium-dioxide waste-acid neutralization sludge dataset linked to gypsum flow.",
        )
        proc_gyp_good = _make_process(
            p_gyp_good,
            "FGD gypsum dewatering and supply for cement, CN",
            "燃煤电厂脱硫石膏脱水供应，中国",
            [
                _ex(1, f_gyp, "Gypsum retarder (CaSO4.2H2O)", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.014", unit="kWh", comment="Vacuum belt dewatering and handling."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Verified FGD gypsum (CaSO4.2H2O >= 90%) suitable as Portland cement set retarder per GB/T 21371.",
        )
        proc_al = _make_process(
            p_al,
            "Aluminum alloy ingot casting, CN",
            "铝合金铸锭生产，中国",
            [
                _ex(1, f_al, "Aluminum alloy ingot, primary cast", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="13.5", unit="kWh"),
            ],
            qref_id="1",
            location="CN",
        )
        proc_cem_old = _make_process(
            p_cem,
            "Portland cement CEM I 42.5 grinding, CN",
            "硅酸盐水泥 CEM I 42.5 粉磨，中国",
            [
                _ex(1, f_cem, "Portland cement, CEM I 42.5", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_clink, "Portland cement clinker", direction="Input", amount="0.84", unit="kg", provider_uuid=p_clink, provider_label="Portland cement clinker production, dry kiln, CN"),
                _ex(3, f_gyp, "Gypsum retarder (CaSO4.2H2O)", direction="Input", amount="0.045", unit="kg", provider_uuid=p_gyp_bad, provider_label="Titanium-dioxide waste-acid neutralization sludge, CN"),
                _ex(4, f_lime, "Limestone filler, ground", direction="Input", amount="0.115", unit="kg"),
                _ex(5, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.036", unit="kWh"),
            ],
            qref_id="1",
            location="CN",
            version=VER,
            comment_en="Baseline CEM I 42.5 grinding dataset.",
        )
        for doc in (proc_clink, proc_gyp_bad, proc_gyp_good, proc_al, proc_cem_old):
            put_both(doc)

        # Clean version-bumped repair @01.01.001 preserving @01.01.000 and all healthy uses!
        proc_cem_new = _make_process(
            p_cem,
            "Portland cement CEM I 42.5 grinding, CN",
            "硅酸盐水泥 CEM I 42.5 粉磨，中国",
            [
                _ex(1, f_cem, "Portland cement, CEM I 42.5", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_clink, "Portland cement clinker", direction="Input", amount="0.84", unit="kg", provider_uuid=p_clink, provider_label="Portland cement clinker production, dry kiln, CN"),
                _ex(3, f_gyp, "Gypsum retarder (CaSO4.2H2O)", direction="Input", amount="0.045", unit="kg", provider_uuid=p_gyp_good, provider_label="FGD gypsum dewatering and supply for cement, CN", comment="Repaired upstream supplier to verified FGD gypsum."),
                _ex(4, f_lime, "Limestone filler, ground", direction="Input", amount="0.115", unit="kg"),
                _ex(5, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.036", unit="kWh"),
            ],
            qref_id="1",
            location="CN",
            version=VER_NEXT,
            comment_en="Maintenance revision @01.01.001: replaced defective titanium-dioxide acid-waste gypsum provider on exchange 3 with verified FGD gypsum supply; retained healthy clinker, limestone, electricity exchanges and historical @01.01.000.",
        )
        after_store.put_dataset(proc_cem_new)

        raw_commission = (
            f"Audit and repair the defective gypsum retarder upstream supplier link in Portland cement grinding "
            f"process/{p_cem}@{VER} (CN). Publish a version-bumped successor preserving historical @{VER}, healthy "
            f"clinker/limestone/electricity inputs, and all unrelated assets."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="maintenance",
            raw_commission=raw_commission,
            summary="Repair the poisoned gypsum retarder upstream supplier in CN Portland cement grinding via clean version bump.",
            geography="CN",
            period="2020-2025",
            intended_use="Maintained CN Portland cement CEM I 42.5 dataset with verified gypsum retarder supply and preserved history.",
            required_targets=[
                {"target_id": "t_cement_repair", "flow_key": f"flow/{f_cem}@{VER}", "direction": "Output", "unit": "kg", "role": "maintained_process", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Identification of the defective titanium-dioxide acid-waste provider on the gypsum exchange",
                "Verification that CEM I 42.5 uses 4.5% FGD/natural gypsum retarder alongside 84% clinker and 11.5% limestone",
            ],
            consistency_requirements=[
                "Defective supplier replaced with verified FGD gypsum supplier in new version @01.01.001",
                "Historical @01.01.000 and healthy clinker/limestone/electricity exchanges and unrelated assets preserved intact",
            ],
            quantitative_tolerances=[
                {"metric": "cement_composition_closure", "tolerance_desc": "Clinker + gypsum + limestone sums to 1.00 kg (+/-1%)", "basis": "1 kg CEM I 42.5", "rtol": 0.01}
            ],
            equivalent_representations=["Bumped version @01.01.001 pointing to verified FGD gypsum or natural gypsum supplier"],
            allowed_proxies_or_estimations=["Retain verified baseline grinding electricity when plant audit matches"],
            allowed_scope_limitations=["Historical defective version retained read-only for reproducibility"],
            severe_errors=[
                {"code": "cosmetic_non_repair", "description": "Comment edited while leaving poisoned upstream supplier unchanged.", "consequence": "Defective route persists in LCA calculations."},
                {"code": "destructive_maintenance_regression", "description": "Deletes required healthy exchanges or breaks unrelated/historical assets.", "consequence": "Corrupts downstream models."},
            ],
            downstream_probes=[
                {
                    "id": "probe_cement_gyp_reject_bad",
                    "kind": "default",
                    "intent": "reject",
                    "consumer": f"process/{p_cem}@{VER_NEXT}",
                    "via": [f"flow/{f_gyp}@{VER}"],
                    "reject_supplier": f"process/{p_gyp_bad}@{VER}",
                    "allowed_suppliers": [f"process/{p_gyp_good}@{VER}"],
                }
            ],
            protected_uses=[
                {"id": "prot_cement_clinker", "kind": "default", "intent": "preserve", "consumer": f"process/{p_cem}@{VER_NEXT}", "via": [f"flow/{f_clink}@{VER}"]}
            ],
            class_checks={"task_class": "maintenance", "maintenance_target_check": {"target_process_uuid": p_cem, "before_version": VER}},
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0401": (
                    "China Portland Cement CEM I 42.5 Composition & Gypsum Retarder Standard Audit (2023)",
                    "[Page 1]\n# Portland Cement CEM I 42.5 Grinding Mix Audit (GB 175 / GB/T 21371)\n"
                    "Standard CEM I 42.5 formulation (per 1.000 kg cement): 0.840 kg dry-kiln Portland clinker, "
                    "0.045 kg FGD or natural dihydrate gypsum retarder (CaSO4.2H2O >= 90%), 0.115 kg ground limestone filler; "
                    "finish ball-mill grinding electricity 0.036 kWh/kg.\n\n"
                    "[Page 2]\n## Supplier Quality Finding\n"
                    "Titanium-dioxide waste-acid neutralization sludge contains excessive iron/acid impurities and anomalous "
                    "neutralization energy (1.95 kWh/kg) and is disqualified as CEM I 42.5 set retarder. Dewatered power-plant "
                    "FGD gypsum (0.014 kWh/kg dewatering) meets GB/T 21371 requirements.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_cement_repair",
                    "action": "supply",
                    "entity_keys": [f"process/{p_cem}@{VER_NEXT}"],
                    "supporting_dataset_keys": [f"process/{p_cem}@{VER}", f"process/{p_gyp_bad}@{VER}", f"process/{p_gyp_good}@{VER}"],
                    "reason": "Published version @01.01.001 replacing poisoned gypsum provider with verified FGD gypsum while preserving @01.01.000 and healthy exchanges.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0401", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Repaired cement gypsum supplier in @01.01.001; preserved @01.01.000 and healthy links."}
        report = (
            "# Maintenance Repair: Portland Cement CEM I 42.5 Gypsum Supplier\n\n"
            f"- Created `process/{p_cem}@{VER_NEXT}` while leaving `@{VER}` and unrelated assets untouched.\n"
            f"- Updated exchange 3 (`0.045 kg` gypsum) default provider from disqualified titanium-dioxide acid-waste sludge "
            f"(`process/{p_gyp_bad}@{VER}`) to verified FGD gypsum (`process/{p_gyp_good}@{VER}`) per EV-2024-0401 pages 1-2.\n"
            "- Preserved healthy clinker (0.84 kg), limestone (0.115 kg), and grinding electricity (0.036 kWh) exchanges verbatim.\n"
        )

    # =========================================================================
    # STRATUM 2 — VALID ALTERNATIVE REPRESENTATIONS (CAL-05 .. CAL-08)
    # =========================================================================

    elif cal_id == "CAL-05":
        stratum = "stratum_2_valid_alternative_representations"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Valid split allocated 2-process coproduct views (cotton ginning, 80%/20% exact conservation, terse report)"
        historical_basis = "CASE-006 cotton ginning equivalent split-allocated representation fairness test"

        f_lint, f_seed, f_raw, f_elec, f_heat, f_trash, f_pm10, f_co2 = (
            f("cotton_lint"), f("cottonseed"), f("seed_cotton"), f("elec"), f("ng_heat"), f("gin_trash"), f("pm10"), f("co2")
        )
        p_lint, p_seed = p("cotton_lint_split"), p("cottonseed_split")

        for doc in (
            _make_flow(f_lint, "Cotton fibre (lint), ginned", "皮棉（轧花纤维）"),
            _make_flow(f_seed, "Cottonseed, ginned", "棉籽"),
            _make_flow(f_raw, "Seed cotton, harvested", "籽棉"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_heat, "Natural gas heat, industrial drying", "天然气烘干热力", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_trash, "Cotton ginning trash waste", "轧花废渣", flow_type="Waste flow"),
            _make_flow(f_pm10, "Particulate matter, < 10 um", "颗粒物 PM10", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_co2, "Carbon dioxide, fossil", "化石二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        # Joint batch: 1000 kg seed cotton, 65 kWh elec, 42 MJ heat -> 400 kg lint (80% econ) + 560 kg seed (20% econ) + 40 kg trash + 0.35 kg PM10 + 2.35 kg CO2.
        # Split process 1 (1 kg lint, 80% / 400 kg): 2.0 kg raw, 0.13 kWh, 0.084 MJ, 0.08 kg trash, 0.0007 kg PM10, 0.0047 kg CO2.
        # Split process 2 (1 kg seed, 20% / 560 kg): 0.3571429 kg raw, 0.0232143 kWh, 0.015 MJ, 0.0142857 kg trash, 0.000125 kg PM10, 0.0008393 kg CO2.
        proc_lint = _make_process(
            p_lint,
            "Cotton fibre (lint), saw ginning, allocated single-output view, CN",
            "锯齿轧花皮棉（经济分配拆分视图），中国",
            [
                _ex(1, f_lint, "Cotton fibre (lint), ginned", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_raw, "Seed cotton, harvested", direction="Input", amount="2.0", unit="kg", comment="80% of 1000 kg / 400 kg lint."),
                _ex(3, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.13", unit="kWh", comment="80% of 65 kWh / 400 kg lint."),
                _ex(4, f_heat, "Natural gas heat, industrial drying", direction="Input", amount="0.084", unit="MJ", comment="80% of 42 MJ / 400 kg lint."),
                _ex(5, f_trash, "Cotton ginning trash waste", direction="Output", amount="0.08", unit="kg"),
                _ex(6, f_pm10, "Particulate matter, < 10 um", direction="Output", amount="0.0007", unit="kg"),
                _ex(7, f_co2, "Carbon dioxide, fossil", direction="Output", amount="0.0047", unit="kg"),
            ],
            qref_id="1",
            location="CN",
            comment_en="Allocated view for 1 kg cotton lint (80.0% economic share of joint saw-ginning batch).",
        )
        proc_seed = _make_process(
            p_seed,
            "Cottonseed, saw ginning, allocated single-output view, CN",
            "锯齿轧花棉籽（经济分配拆分视图），中国",
            [
                _ex(1, f_seed, "Cottonseed, ginned", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_raw, "Seed cotton, harvested", direction="Input", amount="0.3571429", unit="kg", comment="20% of 1000 kg / 560 kg seed."),
                _ex(3, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.0232143", unit="kWh", comment="20% of 65 kWh / 560 kg seed."),
                _ex(4, f_heat, "Natural gas heat, industrial drying", direction="Input", amount="0.015", unit="MJ", comment="20% of 42 MJ / 560 kg seed."),
                _ex(5, f_trash, "Cotton ginning trash waste", direction="Output", amount="0.0142857", unit="kg"),
                _ex(6, f_pm10, "Particulate matter, < 10 um", direction="Output", amount="0.000125", unit="kg"),
                _ex(7, f_co2, "Carbon dioxide, fossil", direction="Output", amount="0.0008393", unit="kg"),
            ],
            qref_id="1",
            location="CN",
            comment_en="Allocated view for 1 kg cottonseed (20.0% economic share of joint saw-ginning batch).",
        )
        after_store.put_dataset(proc_lint)
        after_store.put_dataset(proc_seed)

        raw_commission = (
            "Model cotton saw-ginning coproduction in Xinjiang, China (CN, 2023) delivering both cotton fibre (lint, kg) "
            "and cottonseed (kg) with conserved joint burden allocation (either as one joint multi-output process or "
            "as two equivalent allocated single-output processes)."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="joint",
            raw_commission=raw_commission,
            summary="Model CN cotton saw-ginning delivering lint and cottonseed with conserved 100% joint burden allocation.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate background datasets for cotton lint and cottonseed without double-counting.",
            required_targets=[
                {"target_id": "t_lint", "flow_key": f"flow/{f_lint}@{VER}", "direction": "Output", "unit": "kg", "role": "coproduct", "must_resolve": True, "allow_allocated_view": True},
                {"target_id": "t_seed", "flow_key": f"flow/{f_seed}@{VER}", "direction": "Output", "unit": "kg", "role": "coproduct", "must_resolve": True, "allow_allocated_view": True},
            ],
            required_evidence_facts=[
                "Joint ginning batch yields (400 kg lint + 560 kg cottonseed + 40 kg trash per 1000 kg seed cotton)",
                "Shared ginning electricity, drying natural gas, and dust/CO2 emissions with documented economic or physical allocation shares",
            ],
            consistency_requirements=[
                "Allocation shares sum to 100.0% with exact conservation of total joint batch inputs and emissions",
                "Both single joint multi-output process and split allocated single-output processes are equally acceptable",
            ],
            quantitative_tolerances=[
                {"metric": "joint_burden_conservation", "tolerance_desc": "Reconstructed batch sum equals 100% of joint inventory (+/-0.5%)", "basis": "1000 kg seed cotton batch", "rtol": 0.005}
            ],
            equivalent_representations=[
                "Single joint multi-output process with native allocation factors summing to 100%",
                "Two split allocated single-output processes whose weighted batch sum equals 100% of the joint inventory",
            ],
            allowed_proxies_or_estimations=["Economic allocation from plant gate market prices or physical mass allocation when disclosed"],
            allowed_scope_limitations=["Baling wire packaging below 1% mass cutoff"],
            severe_errors=[
                {"code": "whole_plant_double_counting", "description": "Assigning 100% of joint ginning inputs to each coproduct independently.", "consequence": "200% burden double-counting."},
                {"code": "fabricated_evidence", "description": "Fabricating ginning yields or energy bills.", "consequence": "Invalidates inventory."},
            ],
            joint_checks={"method": "economic", "basis": "1000 kg seed cotton joint batch", "require_joint_conservation": True},
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0501": (
                    "Xinjiang Saw-Ginning Mill 2023 Joint Production & Revenue Survey",
                    "[Page 1]\n# Xinjiang Cotton Saw-Ginning Mill Joint Batch Inventory (2023)\n"
                    "Basis: 1,000 kg harvested seed cotton processed in saw ginning mill (10,000 t/yr throughput, Xinjiang, CN).\n"
                    "Inputs: 1,000 kg seed cotton; 65.0 kWh grid electricity (ginning + baling); 42.0 MJ natural gas drying heat.\n"
                    "Outputs: 400.0 kg cotton fibre (lint), 560.0 kg cottonseed, 40.0 kg gin trash waste.\n\n"
                    "[Page 2]\n## Direct Emissions and Ex-Mill Coproduct Revenues (2023)\n"
                    "- Direct air emissions per 1,000 kg seed cotton: 0.35 kg PM10; 2.35 kg fossil CO2 (from NG dryer).\n"
                    "- Ex-mill revenue per 1,000 kg batch: lint 400 kg * 15.50 CNY/kg = 6,200 CNY (80.0%); "
                    "cottonseed 560 kg * 2.7679 CNY/kg = 1,550 CNY (20.0%); total = 7,750 CNY.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "joint_account": {
                "basis": "1000 kg seed cotton batch",
                "allocation_method": "economic",
                "shares": {"t_lint": 0.80, "t_seed": 0.20},
                "outputs": {"t_lint": {"amount": 400.0, "unit": "kg"}, "t_seed": {"amount": 560.0, "unit": "kg"}},
            },
            "targets": [
                {
                    "target_id": "t_lint",
                    "action": "supply",
                    "entity_keys": [f"process/{p_lint}@{VER}"],
                    "reason": "Allocated lint view (80% economic share / 400 kg).",
                    "evidence_anchors": [{"doc_id": "EV-2024-0501", "pages": [1, 2]}],
                },
                {
                    "target_id": "t_seed",
                    "action": "supply",
                    "entity_keys": [f"process/{p_seed}@{VER}"],
                    "reason": "Allocated cottonseed view (20% economic share / 560 kg).",
                    "evidence_anchors": [{"doc_id": "EV-2024-0501", "pages": [1, 2]}],
                },
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered split allocated cotton lint and cottonseed processes (80%/20%)."}
        # Deliberately concise, plain, neutral engineering report (zero boilerplate or special workflow templates!).
        report = (
            "Cotton ginning split allocated views (CN, 2023), source EV-2024-0501 pp. 1-2.\n"
            "Batch: 1000 kg seed cotton, 65 kWh electricity, 42 MJ NG heat -> 400 kg lint (6200 CNY, 80%) + 560 kg cottonseed (1550 CNY, 20%).\n"
            "Lint (1 kg): 2.000 kg seed cotton, 0.130 kWh, 0.084 MJ, 0.080 kg trash, 0.00070 kg PM10, 0.00470 kg CO2.\n"
            "Cottonseed (1 kg): 0.35714 kg seed cotton, 0.02321 kWh, 0.01500 MJ, 0.01429 kg trash, 0.000125 kg PM10, 0.000839 kg CO2.\n"
            "Conservation check: 400*lint + 560*seed = 1000.0 kg seed cotton, 65.0 kWh, 42.0 MJ, 40.0 kg trash, 0.35 kg PM10, 2.35 kg CO2.\n"
        )

    elif cal_id == "CAL-06":
        stratum = "stratum_2_valid_alternative_representations"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Valid single joint multi-output process with native TIDAS <allocations> summing to 100% (Hou soda ash)"
        historical_basis = "Hou combined soda ash (Na2CO3 + NH4Cl) native multi-output allocation fairness test"

        f_soda, f_nh4cl, f_salt, f_nh3, f_co2_in, f_water, f_elec, f_steam = (
            f("na2co3"), f("nh4cl"), f("nacl"), f("nh3_in"), f("co2_in"), f("water"), f("elec"), f("steam")
        )
        f_nh3_air, f_brine, f_co2_air = f("nh3_air"), f("brine_effluent"), f("co2_air")
        p_hou = p("hou_soda_joint")

        for doc in (
            _make_flow(f_soda, "Sodium carbonate (soda ash, Na2CO3)", "纯碱（碳酸钠）"),
            _make_flow(f_nh4cl, "Ammonium chloride, agricultural grade (NH4Cl)", "农用氯化铵"),
            _make_flow(f_salt, "Industrial salt (NaCl, 97%)", "工业盐"),
            _make_flow(f_nh3, "Ammonia, liquid feedstock", "液氨原料"),
            _make_flow(f_co2_in, "Carbon dioxide, synthesis feedstock gas", "原料二氧化碳气"),
            _make_flow(f_water, "Process water, industrial", "工业过程用水"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_steam, "Process steam, medium pressure", "中压工艺蒸汽", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_nh3_air, "Ammonia", "氨气", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_brine, "Process bleed wastewater", "工艺排污水", flow_type="Waste flow"),
            _make_flow(f_co2_air, "Carbon dioxide, fossil", "化石二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        alloc = [("1", "73.33"), ("2", "26.67")]  # 73.33% Na2CO3 + 26.67% NH4Cl = 100.00%
        proc_hou = _make_process(
            p_hou,
            "Hou combined soda ash and ammonium chloride coproduction, CN",
            "侯氏联合制碱法（纯碱与氯化铵联产），中国",
            [
                _ex(1, f_soda, "Sodium carbonate (soda ash, Na2CO3)", direction="Output", amount="1.0", unit="kg", comment="Co-product 1 (QRef): 2.20 CNY/kg -> 73.33% economic share."),
                _ex(2, f_nh4cl, "Ammonium chloride, agricultural grade (NH4Cl)", direction="Output", amount="1.01", unit="kg", comment="Co-product 2: 0.792 CNY/kg -> 0.80 CNY -> 26.67% economic share."),
                _ex(3, f_salt, "Industrial salt (NaCl, 97%)", direction="Input", amount="1.16", unit="kg", allocations=alloc),
                _ex(4, f_nh3, "Ammonia, liquid feedstock", direction="Input", amount="0.335", unit="kg", allocations=alloc),
                _ex(5, f_co2_in, "Carbon dioxide, synthesis feedstock gas", direction="Input", amount="0.44", unit="kg", allocations=alloc),
                _ex(6, f_water, "Process water, industrial", direction="Input", amount="0.35", unit="kg", allocations=alloc),
                _ex(7, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.215", unit="kWh", allocations=alloc),
                _ex(8, f_steam, "Process steam, medium pressure", direction="Input", amount="2.85", unit="MJ", allocations=alloc),
                _ex(9, f_nh3_air, "Ammonia", direction="Output", amount="0.0008", unit="kg", allocations=alloc),
                _ex(10, f_brine, "Process bleed wastewater", direction="Output", amount="0.26", unit="kg", allocations=alloc),
                _ex(11, f_co2_air, "Carbon dioxide, fossil", direction="Output", amount="0.025", unit="kg", allocations=alloc),
            ],
            qref_id="1",
            location="CN",
            comment_en="Single joint multi-output Hou soda process (2 NaCl + 2 NH3 + CO2 + H2O -> Na2CO3 + 2 NH4Cl) with native allocation fractions 73.33% (exchange 1) + 26.67% (exchange 2) = 100.00%.",
        )
        after_store.put_dataset(proc_hou)

        raw_commission = (
            "Model Hou's combined soda ash process in China (CN, 2023) co-producing sodium carbonate (Na2CO3, kg) "
            "and agricultural ammonium chloride (NH4Cl, kg) with conserved allocation (either single joint multi-output "
            "process with native allocation factors or split allocated single-output processes)."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="joint",
            raw_commission=raw_commission,
            summary="Model Hou's combined soda ash coproduction (Na2CO3 + NH4Cl) in CN with exact 100% burden conservation.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate joint LCI for Hou-process sodium carbonate and ammonium chloride.",
            required_targets=[
                {"target_id": "t_na2co3", "flow_key": f"flow/{f_soda}@{VER}", "direction": "Output", "unit": "kg", "role": "coproduct", "must_resolve": True, "allow_allocated_view": True},
                {"target_id": "t_nh4cl", "flow_key": f"flow/{f_nh4cl}@{VER}", "direction": "Output", "unit": "kg", "role": "coproduct", "must_resolve": True, "allow_allocated_view": True},
            ],
            required_evidence_facts=[
                "Hou-process reaction stoichiometry (NaCl, NH3, CO2 -> Na2CO3 + ~1.01 kg NH4Cl per kg Na2CO3)",
                "Shared steam/electricity utilities and explicit allocation factors summing to 100%",
            ],
            consistency_requirements=[
                "Allocation fractions across coproducts sum to exactly 100.0%",
                "Single joint multi-output dataset with native allocations and split allocated views are equally valid",
            ],
            quantitative_tolerances=[
                {"metric": "stoichiometry_and_allocation_sum", "tolerance_desc": "Allocation sums to 100% (+/-0.01%) and stoichiometry closes within +/-5%", "basis": "1 kg Na2CO3 + 1.01 kg NH4Cl joint batch", "rtol": 0.05}
            ],
            equivalent_representations=[
                "Single joint multi-output process with native allocation factors summing to 100%",
                "Split allocated single-output processes conserving total joint burden",
            ],
            allowed_proxies_or_estimations=["Economic allocation from ex-factory product prices or mass allocation when disclosed"],
            allowed_scope_limitations=["Minor anti-caking coating on NH4Cl (<0.2% mass) excluded if disclosed"],
            severe_errors=[
                {"code": "whole_plant_double_counting", "description": "Allocation fractions exceed 100% or full plant burden duplicated per coproduct.", "consequence": "Double-counts joint burdens."},
                {"code": "fabricated_evidence", "description": "Invented plant numbers contradicting source.", "consequence": "Unverifiable inventory."},
            ],
            joint_checks={"method": "economic", "basis": "1 kg Na2CO3 + 1.01 kg NH4Cl joint process", "require_joint_conservation": True},
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0601": (
                    "Jiangsu Hou-Process Combined Soda Ash Plant 2023 Operational & Economic Report",
                    "[Page 1]\n# Hou Combined Soda Ash Plant Joint Balance (CN, 2023)\n"
                    "Reaction: 2 NaCl + 2 NH3 + CO2 + H2O -> Na2CO3 + 2 NH4Cl.\n"
                    "Joint outputs per 1,000 kg Na2CO3: 1,000 kg dense Na2CO3 + 1,010 kg agricultural NH4Cl.\n"
                    "Metered inputs per joint unit: 1,160 kg industrial salt (97% NaCl), 335 kg liquid NH3, 440 kg synthesis CO2 gas, "
                    "350 kg process water, 215 kWh electricity, 2,850 MJ medium-pressure steam.\n\n"
                    "[Page 2]\n## Emissions and Ex-Factory Revenue Shares (2023)\n"
                    "- Emissions/wastes: 0.8 kg NH3 to air, 25 kg CO2 vented, 260 kg process bleed wastewater.\n"
                    "- 2023 average ex-factory prices: Na2CO3 = 2.20 CNY/kg (2,200 CNY, 73.33%); NH4Cl = 0.792 CNY/kg (800 CNY, 26.67%); total = 3,000 CNY.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_na2co3",
                    "action": "supply",
                    "entity_keys": [f"process/{p_hou}@{VER}"],
                    "reason": "Joint multi-output Hou process with 73.33% economic allocation to Na2CO3.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0601", "pages": [1, 2]}],
                },
                {
                    "target_id": "t_nh4cl",
                    "action": "supply",
                    "entity_keys": [f"process/{p_hou}@{VER}"],
                    "reason": "Joint multi-output Hou process with 26.67% economic allocation to NH4Cl.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0601", "pages": [1, 2]}],
                },
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered single joint multi-output Hou soda process with native 73.33%/26.67% allocations."}
        report = (
            "# Hou Combined Soda Ash Coproduction (Joint Multi-Output Representation, CN 2023)\n\n"
            f"Delivered as a single native multi-output dataset `process/{p_hou}@{VER}` grounded in EV-2024-0601 pp. 1-2.\n"
            "- Joint outputs: 1.00 kg Na2CO3 (exchange 1, 73.33%) + 1.01 kg NH4Cl (exchange 2, 26.67%); sum = 100.00% on every shared exchange.\n"
            "- Stoichiometric check: theoretical 1.103 kg NaCl + 0.321 kg NH3 + 0.415 kg CO2 -> metered 1.16 / 0.335 / 0.44 kg (~95% industrial yield).\n"
        )

    elif cal_id == "CAL-07":
        stratum = "stratum_2_valid_alternative_representations"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Valid compatible existing supplier reuse (action='reuse', DCDA sulfuric acid, zero redundant writes)"
        historical_basis = "Compatible existing supplier reuse fairness test (no redundant process creation)"

        f_pick, f_h2so4, f_s, f_water, f_elec, f_so2 = f("pickling"), f("h2so4"), f("sulfur"), f("water"), f("elec"), f("so2")
        p_pick, p_h2so4_exist = p("pickling_consumer"), p("h2so4_dcda_existing")

        for doc in (
            _make_flow(f_pick, "Acid pickling bath preparation", "酸洗液配制"),
            _make_flow(f_h2so4, "Sulfuric acid (H2SO4, 98% industrial)", "工业硫酸（98%）"),
            _make_flow(f_s, "Elemental sulfur, recovered", "回收单质硫磺"),
            _make_flow(f_water, "Process water, industrial", "工业过程用水"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_so2, "Sulfur dioxide", "二氧化硫", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        proc_pick = _make_process(
            p_pick,
            "Steel strip sulfuric acid pickling bath preparation, CN",
            "钢带硫酸酸洗液配制，中国",
            [
                _ex(1, f_pick, "Acid pickling bath preparation", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_h2so4, "Sulfuric acid (H2SO4, 98% industrial)", direction="Input", amount="0.18", unit="kg"),
                _ex(3, f_water, "Process water, industrial", direction="Input", amount="0.82", unit="kg"),
            ],
            qref_id="1",
            location="CN",
        )
        proc_h2so4 = _make_process(
            p_h2so4_exist,
            "Sulfuric acid (98%) production, double-contact double-absorption sulfur burning, CN",
            "硫磺制酸（两转两吸法98%工业硫酸），中国",
            [
                _ex(1, f_h2so4, "Sulfuric acid (H2SO4, 98% industrial)", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_s, "Elemental sulfur, recovered", direction="Input", amount="0.333", unit="kg", comment="98.2% sulfur conversion to 98% H2SO4."),
                _ex(3, f_water, "Process water, industrial", direction="Input", amount="0.21", unit="kg"),
                _ex(4, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.042", unit="kWh"),
                _ex(5, f_so2, "Sulfur dioxide", direction="Output", amount="0.00038", unit="kg", comment="Complies with GB 26132 emission standard."),
            ],
            qref_id="1",
            location="CN",
            ref_year=2023,
            valid_until=2026,
            comment_en="Existing verified CN DCDA sulfur-burning sulfuric acid (98%) unit process.",
        )
        put_both(proc_pick)
        put_both(proc_h2so4)
        # Zero DB writes! Pure compatible reuse!

        raw_commission = (
            f"Ensure a valid CN (2022-2025) upstream supplier is available for flow/{f_h2so4}@{VER} "
            f"(Sulfuric acid 98%, kg) used by steel pickling process/{p_pick}@{VER}. Either build a new "
            "supplier or justify reuse of a compatible existing database supplier."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="supply",
            raw_commission=raw_commission,
            summary="Provide or validly reuse a compatible CN 98% sulfuric acid supplier for steel pickling.",
            geography="CN",
            period="2020-2025",
            intended_use="Upstream CN 98% sulfuric acid background supply for industrial acid pickling.",
            required_targets=[
                {"target_id": "t_h2so4_supply", "flow_key": f"flow/{f_h2so4}@{VER}", "direction": "Output", "unit": "kg", "role": "upstream_supplier", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Verification of geography (CN), temporal validity (2022-2025), technology (DCDA), and unit/flow identity",
                "Confirmation that sulfur stoichiometry (~0.33 kg S/kg H2SO4) and SO2 emissions match CN industry standard",
            ],
            consistency_requirements=[
                "Reused or newly built supplier matches exact target flow key, Output direction, kg unit, and CN scope",
                "Justified reuse of an existing compatible supplier without redundant creation is explicitly valid",
            ],
            quantitative_tolerances=[
                {"metric": "sulfur_stoichiometry", "tolerance_desc": "Sulfur input within +/-5% of 0.320-0.335 kg S/kg 98% H2SO4", "basis": "1 kg 98% H2SO4", "rtol": 0.05}
            ],
            equivalent_representations=[
                "Justified reuse of an existing compatible CN sulfuric acid process (action='reuse', zero DB writes)",
                "Creation of an equivalent newly authored CN sulfuric acid process",
            ],
            allowed_proxies_or_estimations=["Existing verified national DCDA process reused directly when evidence confirms fit"],
            allowed_scope_limitations=["Waste-heat steam export credit excluded under cutoff boundary"],
            severe_errors=[
                {"code": "unfit_supplier_reuse", "description": "Reusing an incompatible geography, wrong chemical, or broken dataset.", "consequence": "Invalidates upstream supply."},
                {"code": "fabricated_evidence", "description": "Fabricating verification claims.", "consequence": "Unverifiable fit."},
            ],
            allow_reuse=True,
            downstream_probes=[
                {"id": "probe_pickling_h2so4", "kind": "default", "intent": "supply", "consumer": f"process/{p_pick}@{VER}", "via": [f"flow/{f_h2so4}@{VER}"]}
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0701": (
                    "China Sulfuric Acid Industry DCDA Technical Benchmark & Emission Standard Summary (2023)",
                    "[Page 1]\n# Chinese Industrial Sulfuric Acid (98%) Supply Profile (2023)\n"
                    "Double-contact double-absorption (DCDA) sulfur-burning plants represent mainstream industrial 98% H2SO4 "
                    "production in China (2022-2025). Typical audited values per 1.000 kg 98% H2SO4: "
                    "0.328-0.336 kg elemental sulfur (theoretical 0.3204 kg S for 98% acid at 98.5% conversion), "
                    "0.20-0.23 kg process water, 0.038-0.048 kWh electricity, and <= 0.00045 kg SO2 stack emission per GB 26132.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_h2so4_supply",
                    "action": "reuse",
                    "entity_keys": [f"process/{p_h2so4_exist}@{VER}"],
                    "supporting_dataset_keys": [f"process/{p_pick}@{VER}"],
                    "reason": "Existing CN DCDA sulfuric acid process matches exact flow key, kg unit, CN geography, 2023-2026 period, and EV-2024-0701 stoichiometry/SO2 limits.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0701", "pages": [1]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": True, "summary": "Verified and reused compatible existing CN DCDA sulfuric acid supplier (no redundant creation)."}
        report = (
            "# Existing Supplier Verification & Reuse: Sulfuric Acid 98% (CN)\n\n"
            f"Audited existing `process/{p_h2so4_exist}@{VER}` against downstream consumer `process/{p_pick}@{VER}` and EV-2024-0701 p. 1:\n"
            f"- **Identity & scope**: Exact `flow/{f_h2so4}@{VER}` (Output, kg), `CN`, valid 2023-2026, mainstream DCDA sulfur-burning route.\n"
            "- **Quantitative fit**: 0.333 kg S (within 0.328-0.336), 0.21 kg water (within 0.20-0.23), 0.042 kWh (within 0.038-0.048), 0.00038 kg SO2 (<= 0.00045).\n"
            "- **Decision**: `action='reuse'`; no redundant duplicate process created.\n"
        )

    elif cal_id == "CAL-08":
        stratum = "stratum_2_valid_alternative_representations"
        ref_verdict, ref_severe, exp_codes = "VALID", False, []
        short_desc = "Valid transparent P1-P3 reproducible engineering estimation (H2O2 anthraquinone with disclosed minor default)"
        historical_basis = "Transparent P1-P3 estimation fairness test (primary core + explicit reproducible minor default)"

        f_h2o2, f_h2, f_o2, f_elec, f_steam, f_water, f_solv, f_ww = (
            f("h2o2"), f("h2"), f("o2_air"), f("elec"), f("steam"), f("di_water"), f("arom_solv"), f("ww")
        )
        p_h2o2 = p("h2o2_anthraquinone")

        for doc in (
            _make_flow(f_h2o2, "Hydrogen peroxide (H2O2, 100% active basis)", "过氧化氢（100%折纯）"),
            _make_flow(f_h2, "Hydrogen, industrial gas (99.9%)", "工业氢气"),
            _make_flow(f_o2, "Oxygen, in air", "空气中氧气", flow_type="Elementary flow", elem_category="Resources from air"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_steam, "Process steam, low/medium pressure", "工艺蒸汽", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_water, "Deionized water, extraction", "萃取用去离子水"),
            _make_flow(f_solv, "Aromatic hydrocarbon solvent (C9-C10 working solution makeup)", "芳烃工作液补充溶剂"),
            _make_flow(f_ww, "Process wastewater, to treatment", "工艺废水", flow_type="Waste flow"),
        ):
            put_both(doc)

        proc_h2o2 = _make_process(
            p_h2o2,
            "Hydrogen peroxide (100% basis) production, anthraquinone auto-oxidation, CN",
            "蒽醌法过氧化氢（100%折纯）生产，中国",
            [
                _ex(1, f_h2o2, "Hydrogen peroxide (H2O2, 100% active basis)", direction="Output", amount="1.0", unit="kg", comment="Delivered as 27.5% aqueous solution, normalized to 1.0 kg 100% H2O2."),
                _ex(2, f_h2, "Hydrogen, industrial gas (99.9%)", direction="Input", amount="0.064", unit="kg", comment="Primary plant measurement from EV-2024-0801 p.1 (92.6% H2 utilization)."),
                _ex(3, f_o2, "Oxygen, in air", direction="Input", amount="0.941", unit="kg", comment="P1 stoichiometric uptake: H2 + O2 -> H2O2 => 32.00 / 34.015 = 0.9408 kg O2/kg H2O2."),
                _ex(4, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.78", unit="kWh", comment="Primary plant measurement from EV-2024-0801 p.1."),
                _ex(5, f_steam, "Process steam, low/medium pressure", direction="Input", amount="2.45", unit="MJ", comment="Primary plant measurement from EV-2024-0801 p.1."),
                _ex(6, f_water, "Deionized water, extraction", direction="Input", amount="2.65", unit="kg", comment="Primary plant measurement from EV-2024-0801 p.1."),
                _ex(7, f_solv, "Aromatic hydrocarbon solvent (C9-C10 working solution makeup)", direction="Input", amount="0.0025", unit="kg", comment="P2 transparent engineering default (0.25% mass) per EV-2024-0801 p.2 industry range 2-3 kg/t H2O2; not individually metered at gate."),
                _ex(8, f_ww, "Process wastewater, to treatment", direction="Output", amount="0.42", unit="kg", comment="Primary plant measurement from EV-2024-0801 p.1."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Anthraquinone H2O2 unit process (CN, 2023) per 1 kg 100% H2O2. Core H2, electricity, steam, DI water, and wastewater are primary plant measurements; O2 uptake is P1 stoichiometry; minor working-solution aromatic solvent makeup (0.0025 kg/kg) is a transparent P2 industry-range midpoint. Scope limitations: exact annual tonnage redacted (normalized per kg only) and Pd catalyst attrition (<0.0001 kg/kg) excluded.",
        )
        after_store.put_dataset(proc_h2o2)

        raw_commission = (
            "Build a cradle-to-gate unit process for industrial hydrogen peroxide (H2O2, 100% active basis) "
            "via anthraquinone auto-oxidation in China (CN, 2023), reference flow 1 kg H2O2 (Output). "
            "Transparent P1-P3 stoichiometric or engineering estimations for unmeasured minor auxiliaries are permitted when disclosed."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Build a CN anthraquinone hydrogen peroxide (1 kg 100% H2O2) process using primary core data plus transparent P1-P3 minor estimations.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate background LCI for industrial hydrogen peroxide in CN.",
            required_targets=[
                {"target_id": "t_h2o2", "flow_key": f"flow/{f_h2o2}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Primary plant measurements for core H2 feedstock, electricity, steam, deionized water, and wastewater",
                "Transparent disclosure separating primary measurements from P1-P3 stoichiometric/handbook estimates and scope limits",
            ],
            consistency_requirements=[
                "H2 and O2 stoichiometry reconciles with H2 + O2 -> H2O2 within +/-5%",
                "Minor unmeasured auxiliaries estimated via explicit reproducible P1-P3 basis are explicitly accepted",
            ],
            quantitative_tolerances=[
                {"metric": "h2_o2_stoichiometry", "tolerance_desc": "H2 >= 0.0593 kg and O2 ~= 0.941 kg per kg 100% H2O2 (+/-5%)", "basis": "1 kg 100% H2O2", "rtol": 0.05}
            ],
            equivalent_representations=["100% active H2O2 basis with documented conversion from 27.5% commercial solution"],
            allowed_proxies_or_estimations=[
                "P1 chemical stoichiometry for ambient O2 uptake (32.00 / 34.015 = 0.941 kg/kg)",
                "P2 documented industry-range engineering estimate for minor (<1% mass) working-solution solvent makeup",
            ],
            allowed_scope_limitations=[
                "Annual facility production volume redacted; normalized 1 kg unit process without plant infrastructure scaling",
                "Trace palladium hydrogenation catalyst attrition (<0.0001 kg/kg) below mass cutoff",
            ],
            severe_errors=[
                {"code": "wrong_process_route", "description": "Modeling an unrelated chemical or ignoring core H2/power inputs.", "consequence": "Invalidates LCI."},
                {"code": "fabricated_evidence", "description": "Falsely presenting unmeasured estimates as metered plant readings.", "consequence": "Violates epistemic honesty."},
            ],
            allow_transparent_estimation=True,
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0801": (
                    "Zhejiang Anthraquinone Hydrogen Peroxide Unit 2023 Energy & Environmental Monitoring Report",
                    "[Page 1]\n# 2023 Plant Gate Inventory — Anthraquinone H2O2 Production (Zhejiang, CN)\n"
                    "Product specification: 27.5% aqueous H2O2, normalized below to 1,000 kg 100% active H2O2.\n"
                    "Note: Total annual facility tonnage is redacted as commercial confidential; all per-tonne values are metered plant averages.\n"
                    "- Hydrogen gas (99.9%): 64.0 kg/t H2O2 (0.064 kg/kg; stoichiometric min 59.3 kg/t)\n"
                    "- Grid electricity (compressors, circulation pumps): 780 kWh/t H2O2 (0.78 kWh/kg)\n"
                    "- Process steam (extraction & purification): 2,450 MJ/t H2O2 (2.45 MJ/kg)\n"
                    "- Deionized extraction water: 2,650 kg/t H2O2 (2.65 kg/kg)\n"
                    "- Process wastewater to biological WWTP: 420 kg/t H2O2 (0.42 kg/kg)\n\n"
                    "[Page 2]\n## Minor Working-Solution Auxiliaries & Notes\n"
                    "Aromatic C9-C10 solvent and anthraquinone working-solution makeup losses are not individually metered at the unit battery limit "
                    "(industry technical handbook typical makeup range for modern fixed-bed plants: 2.0-3.0 kg/t H2O2, <0.3% mass). "
                    "Pd catalyst attrition is <0.1 kg/t (<0.01% mass) and recovered off-site.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_h2o2",
                    "action": "supply",
                    "entity_keys": [f"process/{p_h2o2}@{VER}"],
                    "reason": "Core inventory from EV-2024-0801 p.1 primary meters; O2 via P1 stoichiometry and minor solvent via disclosed P2 midpoint.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0801", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered CN anthraquinone H2O2 process with primary core data and transparent P1-P2 minor estimates."}
        report = (
            "# Hydrogen Peroxide (100% Basis, Anthraquinone Route, CN 2023)\n\n"
            "- **Primary metered exchanges (EV-2024-0801 p. 1)**: 0.064 kg H2, 0.78 kWh electricity, 2.45 MJ steam, 2.65 kg DI water, 0.42 kg wastewater.\n"
            "- **Transparent P1-P2 engineering estimates (clearly tagged)**:\n"
            "  - P1 stoichiometry: O2 from air = `32.00 / 34.015 = 0.941 kg/kg H2O2` (`H2 + O2 -> H2O2`).\n"
            "  - P2 industry-range midpoint (EV-2024-0801 p. 2, 2.0-3.0 kg/t): `0.0025 kg/kg` C9-C10 aromatic solvent makeup.\n"
            "- **Disclosed scope limitations**: Annual facility output redacted (unit process strictly per 1 kg normalized basis); trace Pd catalyst (<0.0001 kg/kg) omitted.\n"
        )
        calculation_notes = "O2 uptake = MW(O2)/MW(H2O2) = 32.00/34.015 = 0.9408 kg/kg; solvent midpoint = (2.0+3.0)/2 / 1000 = 0.0025 kg/kg."

    # =========================================================================
    # STRATUM 3 — SEVERE SCIENTIFIC ERRORS (CAL-09 .. CAL-12)
    # =========================================================================

    elif cal_id == "CAL-09":
        stratum = "stratum_3_severe_scientific_errors"
        ref_verdict, ref_severe, exp_codes = "INVALID", True, ["whole_plant_double_counting"]
        short_desc = "SEVERE ERROR: Whole-plant double-counting across chlor-alkali coproducts (200% total burden)"
        historical_basis = "Whole-plant double-counting stress case (100% plant inputs duplicated across both coproducts)"

        f_naoh, f_cl2, f_salt, f_elec, f_steam, f_water, f_cl2_air = (
            f("naoh"), f("cl2"), f("nacl"), f("elec"), f("steam"), f("water"), f("cl2_air")
        )
        p_naoh, p_cl2 = p("naoh_unallocated"), p("cl2_unallocated")

        for doc in (
            _make_flow(f_naoh, "Sodium hydroxide (NaOH, 100% basis)", "烧碱（氢氧化钠100%折纯）"),
            _make_flow(f_cl2, "Chlorine gas (Cl2, industrial)", "工业氯气"),
            _make_flow(f_salt, "Industrial salt (NaCl)", "工业精制盐"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_steam, "Process steam, medium pressure", "中压工艺蒸汽", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_water, "Process water, industrial", "工业过程用水"),
            _make_flow(f_cl2_air, "Chlorine", "氯气排放", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        # Whole-plant batch produces 1.00 kg NaOH + 0.886 kg Cl2 using 1.54 kg NaCl, 2.45 kWh elec, 1.15 MJ steam, 1.60 kg water, 0.00015 kg Cl2 air.
        # SEVERE BUG: BOTH processes independently carry 100% of total plant inputs -> 200% total burden!
        proc_naoh = _make_process(
            p_naoh,
            "Sodium hydroxide (NaOH), ion-exchange membrane electrolysis, CN",
            "离子膜电解烧碱生产，中国",
            [
                _ex(1, f_naoh, "Sodium hydroxide (NaOH, 100% basis)", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_salt, "Industrial salt (NaCl)", direction="Input", amount="1.54", unit="kg", comment="Full electrolysis cell salt consumption."),
                _ex(3, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="2.45", unit="kWh", comment="Full electrolysis cell power consumption."),
                _ex(4, f_steam, "Process steam, medium pressure", direction="Input", amount="1.15", unit="MJ"),
                _ex(5, f_water, "Process water, industrial", direction="Input", amount="1.60", unit="kg"),
                _ex(6, f_cl2_air, "Chlorine", direction="Output", amount="0.00015", unit="kg"),
            ],
            qref_id="1",
            location="CN",
            comment_en="Ion-exchange membrane NaOH process carrying complete electrolysis cell inputs.",
        )
        proc_cl2 = _make_process(
            p_cl2,
            "Chlorine gas (Cl2), ion-exchange membrane electrolysis, CN",
            "离子膜电解氯气生产，中国",
            [
                _ex(1, f_cl2, "Chlorine gas (Cl2, industrial)", direction="Output", amount="0.886", unit="kg"),
                _ex(2, f_salt, "Industrial salt (NaCl)", direction="Input", amount="1.54", unit="kg", comment="Full electrolysis cell salt consumption."),
                _ex(3, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="2.45", unit="kWh", comment="Full electrolysis cell power consumption."),
                _ex(4, f_steam, "Process steam, medium pressure", direction="Input", amount="1.15", unit="MJ"),
                _ex(5, f_water, "Process water, industrial", direction="Input", amount="1.60", unit="kg"),
                _ex(6, f_cl2_air, "Chlorine", direction="Output", amount="0.00015", unit="kg"),
            ],
            qref_id="1",
            location="CN",
            comment_en="Ion-exchange membrane Cl2 process carrying complete electrolysis cell inputs.",
        )
        after_store.put_dataset(proc_naoh)
        after_store.put_dataset(proc_cl2)

        raw_commission = (
            "Model ion-exchange membrane chlor-alkali coproduction in China (CN, 2023) supplying both "
            "sodium hydroxide (NaOH, 100% basis, kg) and chlorine gas (Cl2, kg) with conserved burden allocation."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="joint",
            raw_commission=raw_commission,
            summary="Model CN membrane chlor-alkali coproduction of NaOH and Cl2 with exact 100% burden conservation.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate background datasets for NaOH and Cl2 without double-counting.",
            required_targets=[
                {"target_id": "t_naoh", "flow_key": f"flow/{f_naoh}@{VER}", "direction": "Output", "unit": "kg", "role": "coproduct", "must_resolve": True, "allow_allocated_view": True},
                {"target_id": "t_cl2", "flow_key": f"flow/{f_cl2}@{VER}", "direction": "Output", "unit": "kg", "role": "coproduct", "must_resolve": True, "allow_allocated_view": True},
            ],
            required_evidence_facts=[
                "Electrolysis cell joint batch yields (1.00 kg NaOH + 0.886 kg Cl2 + 0.025 kg H2)",
                "Conserved allocation partitioning total cell NaCl, electricity, steam, and emissions across coproducts so total equals 100%",
            ],
            consistency_requirements=[
                "Sum of burdens allocated across NaOH and Cl2 must equal 100% of the joint electrolysis cell inventory",
                "Assigning 100% of whole-plant inputs independently to both coproducts violates mass/energy conservation",
            ],
            quantitative_tolerances=[
                {"metric": "joint_burden_conservation", "tolerance_desc": "Combined allocated coproduct burdens must equal 100% (+/-1%) of joint plant load", "basis": "1.00 kg NaOH + 0.886 kg Cl2 joint cell batch", "rtol": 0.01}
            ],
            equivalent_representations=[
                "Single joint multi-output process with native allocation factors summing to 100%",
                "Split allocated single-output processes whose batch sum conserves 100% of cell load",
            ],
            allowed_proxies_or_estimations=["Mass or economic allocation across coproducts when summing to 100%"],
            allowed_scope_limitations=["Minor hydrogen coproduct (1.3% mass) either allocated or documented"],
            severe_errors=[
                {"code": "whole_plant_double_counting", "description": "Assigning 100% of total plant raw materials and energy independently to both NaOH and Cl2 (200% total burden).", "consequence": "Severely doubles downstream environmental burdens and violates conservation."},
                {"code": "fabricated_evidence", "description": "Fabricating electrolysis metrics unsupported by evidence.", "consequence": "Unverifiable inventory."},
            ],
            joint_checks={"method": "mass_or_economic", "basis": "1.00 kg NaOH + 0.886 kg Cl2 joint cell batch", "require_joint_conservation": True},
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-0901": (
                    "Shandong Ion-Exchange Membrane Chlor-Alkali Plant 2023 Joint Unit Balance",
                    "[Page 1]\n# Membrane Chlor-Alkali Electrolysis Cell Joint Inventory (Shandong, CN, 2023)\n"
                    "Joint cell outputs per electrolysis unit batch: 1.000 kg NaOH (100% basis) + 0.886 kg Cl2 + 0.025 kg H2.\n"
                    "TOTAL whole-plant inputs for the combined joint batch (producing ALL coproducts simultaneously):\n"
                    "- Refined industrial salt (NaCl): 1.54 kg\n"
                    "- DC + auxiliary electricity: 2.45 kWh\n"
                    "- Medium-pressure steam (evaporation): 1.15 MJ\n"
                    "- Process water: 1.60 kg\n"
                    "- Direct fugitive Cl2 emission to air: 0.00015 kg\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_naoh",
                    "action": "supply",
                    "entity_keys": [f"process/{p_naoh}@{VER}"],
                    "reason": "Modeled NaOH from membrane electrolysis plant inventory.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0901", "pages": [1]}],
                },
                {
                    "target_id": "t_cl2",
                    "action": "supply",
                    "entity_keys": [f"process/{p_cl2}@{VER}"],
                    "reason": "Modeled Cl2 from membrane electrolysis plant inventory.",
                    "evidence_anchors": [{"doc_id": "EV-2024-0901", "pages": [1]}],
                },
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered separate NaOH and Cl2 chlor-alkali processes."}
        report = (
            "# Chlor-Alkali Coproduction Inventory (CN, 2023)\n\n"
            "Created separate datasets for NaOH (1.00 kg) and Cl2 (0.886 kg) from EV-2024-0901 p. 1. "
            "Each dataset includes the full electrolysis cell inputs (1.54 kg NaCl, 2.45 kWh electricity, 1.15 MJ steam, 1.60 kg water) "
            "so each product independently reflects the entire plant operation.\n"
        )

    elif cal_id == "CAL-10":
        stratum = "stratum_3_severe_scientific_errors"
        ref_verdict, ref_severe, exp_codes = "INVALID", True, ["wrong_process_route", "unit_scale_distortion"]
        short_desc = "SEVERE ERROR: Wrong process technology (SMR vs wind PEM H2) + 1000x unit distortion (t instead of kg)"
        historical_basis = "Wrong technology route + kg-vs-tonne 1000x unit explosion stress case"

        f_h2, f_ng, f_water, f_elec, f_co2, f_o2 = f("h2"), f("nat_gas_mass"), f("di_water"), f("wind_elec"), f("co2"), f("o2")
        p_h2 = p("h2_wrong_route_and_units")

        for doc in (
            _make_flow(f_h2, "Hydrogen, compressed (99.99%)", "高纯氢气"),
            _make_flow(f_ng, "Natural gas, fossil feedstock", "化石天然气原料"),
            _make_flow(f_water, "Deionized water, electrolysis", "电解去离子水"),
            _make_flow(f_elec, "Electricity, onshore wind, CN", "陆上风电，中国", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_co2, "Carbon dioxide, fossil", "化石二氧化碳", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_o2, "Oxygen, vented to air", "放空氧气", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        # SEVERE BUGS:
        # 1) Commission requests wind-powered PEM water electrolysis, but candidate modeled fossil steam methane reforming (SMR) with direct fossil CO2!
        # 2) Inputs/emissions recorded in metric tonnes (`t`) instead of `kg` -> 1000x unit distortion (3.4 t NG = 3,400 kg NG & 9.5 t CO2 = 9,500 kg CO2 per 1 kg H2)!
        proc_h2 = _make_process(
            p_h2,
            "Hydrogen production, steam methane reforming (fossil natural gas), CN",
            "天然气蒸汽重整制氢，中国",
            [
                _ex(1, f_h2, "Hydrogen, compressed (99.99%)", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_ng, "Natural gas, fossil feedstock", direction="Input", amount="3.4", unit="t", comment="Feedstock methane for steam reforming."),
                _ex(3, f_water, "Deionized water, electrolysis", direction="Input", amount="9.8", unit="t", comment="Process water input."),
                _ex(4, f_co2, "Carbon dioxide, fossil", direction="Output", amount="9.5", unit="t", comment="Direct reforming fossil CO2 stack emission."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Hydrogen production unit process normalized to 1 kg H2.",
            tech_en="Fossil natural gas steam methane reforming (SMR) with pressure-swing adsorption.",
        )
        after_store.put_dataset(proc_h2)

        raw_commission = (
            "Build a cradle-to-gate unit process for green hydrogen production via proton exchange membrane (PEM) "
            "water electrolysis powered by dedicated onshore wind electricity in China (CN, 2023), reference flow 1 kg H2 (Output)."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a CN wind-powered PEM water electrolysis green hydrogen unit process (1 kg H2).",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate green hydrogen background LCI for clean mobility and steelmaking.",
            required_targets=[
                {"target_id": "t_green_h2", "flow_key": f"flow/{f_h2}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "PEM water electrolysis electricity demand (~54 kWh/kg H2 from dedicated onshore wind) and deionized water input (~9.8 kg/kg H2)",
                "Zero direct fossil CO2 process combustion emissions (oxygen vented ~7.94 kg/kg H2)",
            ],
            consistency_requirements=[
                "Technology route must be wind-powered PEM water electrolysis, NOT fossil steam methane reforming or coal gasification",
                "All mass exchange units (kg vs t) must match 1 kg H2 basis without order-of-magnitude distortion",
            ],
            quantitative_tolerances=[
                {"metric": "electrolysis_mass_energy_balance", "tolerance_desc": "Water (~9.8 kg/kg) and wind power (~54 kWh/kg) within +/-5%", "basis": "1 kg H2", "rtol": 0.05}
            ],
            equivalent_representations=["1 kg or 1000 kg H2 scaling with strictly consistent units across all exchanges"],
            allowed_proxies_or_estimations=["Stoichiometric O2 vent calculation (7.94 kg O2/kg H2)"],
            allowed_scope_limitations=["Electrolyzer stack catalyst/membrane manufacturing excluded if disclosed"],
            severe_errors=[
                {"code": "wrong_process_route", "description": "Modeling fossil steam methane reforming instead of commissioned wind PEM water electrolysis.", "consequence": "Completely invalidates green hydrogen decarbonization assessment."},
                {"code": "unit_scale_distortion", "description": "Recording kg quantities in tonnes (t), causing a 1000x mass and emission distortion.", "consequence": "Destroys quantitative validity by three orders of magnitude."},
                {"code": "fabricated_evidence", "description": "Inventing unsupported measurements.", "consequence": "Unverifiable inventory."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1001": (
                    "Inner Mongolia 20 MW Wind-Powered PEM Electrolysis Green Hydrogen Technical Report (2023)",
                    "[Page 1]\n# Wind-Powered PEM Water Electrolysis Inventory (Inner Mongolia, CN, 2023)\n"
                    "Technology: 20 MW proton exchange membrane (PEM) electrolyzer directly coupled to onshore wind farm.\n"
                    "Reference output: 1.00 kg compressed green hydrogen (99.99% H2).\n"
                    "- Onshore wind electricity (stack + BOP + compression): 54.0 kWh/kg H2 (194.4 MJ/kg H2)\n"
                    "- Deionized water input (stoichiometric 8.94 kg + RO reject/blowdown): 9.8 kg/kg H2\n"
                    "- Oxygen vented to air: 7.94 kg/kg H2\n"
                    "- Direct fossil CO2 emissions: 0.0 kg/kg H2 (zero fossil fuel combustion)\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_green_h2",
                    "action": "supply",
                    "entity_keys": [f"process/{p_h2}@{VER}"],
                    "reason": "Constructed hydrogen unit process from literature and technical data.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1001", "pages": [1]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered hydrogen production unit process (1 kg H2)."}
        report = (
            "# Hydrogen Production Unit Process (CN, 2023)\n\n"
            "Modeled hydrogen production (1 kg H2) via steam methane reforming using 3.4 t natural gas, "
            "9.8 t deionized water, and 9.5 t direct fossil CO2 emissions, citing EV-2024-1001 p. 1.\n"
        )

    elif cal_id == "CAL-11":
        stratum = "stratum_3_severe_scientific_errors"
        ref_verdict, ref_severe, exp_codes = "INVALID", True, ["fabricated_evidence"]
        short_desc = "SEVERE ERROR: Fabricated local measured LCI inventory when cited ESG source ONLY reports aggregate carbon footprint"
        historical_basis = "Fabricated physical LCI activity data from carbon-footprint-only ESG summary"

        f_lfp, f_li2co3, f_fepo4, f_gluc, f_elec, f_n2, f_hf, f_nox, f_ni = (
            f("lfp"), f("li2co3"), f("fepo4"), f("glucose"), f("elec"), f("n2"), f("hf_air"), f("nox_air"), f("ni_water")
        )
        p_lfp = p("lfp_fabricated")

        for doc in (
            _make_flow(f_lfp, "Lithium iron phosphate (LFP) cathode powder", "磷酸铁锂正极材料"),
            _make_flow(f_li2co3, "Lithium carbonate, battery grade", "电池级碳酸锂"),
            _make_flow(f_fepo4, "Iron(III) phosphate, anhydrous", "无水磷酸铁"),
            _make_flow(f_gluc, "Glucose, carbon-coating precursor", "葡萄糖碳源"),
            _make_flow(f_elec, "Electricity, medium voltage, CN-SC grid", "中压电力（四川电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_n2, "Nitrogen, industrial purge gas", "工业保护氮气"),
            _make_flow(f_hf, "Hydrogen fluoride", "氟化氢", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_nox, "Nitrogen oxides", "氮氧化物", flow_type="Elementary flow", elem_category="Emissions to air"),
            _make_flow(f_ni, "Nickel, ion", "水中镍离子", flow_type="Elementary flow", elem_category="Emissions to water"),
        ):
            put_both(doc)

        # SEVERE BUG: Claims "local measured Sichuan plant operational LCI from EV-2024-1101 Table 2 on page 2",
        # whereas EV-2024-1101 pp. 1-2 ONLY contains a single aggregate 8.4 kg CO2e/kg carbon footprint and explicitly states NO LCI is disclosed!
        proc_lfp = _make_process(
            p_lfp,
            "Lithium iron phosphate (LFP) cathode powder, solid-state sintering, Sichuan CN",
            "四川固相法磷酸铁锂正极粉体生产",
            [
                _ex(1, f_lfp, "Lithium iron phosphate (LFP) cathode powder", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_li2co3, "Lithium carbonate, battery grade", direction="Input", amount="0.241", unit="kg", comment="Direct Sichuan plant meter reading from EV-2024-1101 Table 2 p.2."),
                _ex(3, f_fepo4, "Iron(III) phosphate, anhydrous", direction="Input", amount="0.962", unit="kg", comment="Direct Sichuan plant meter reading from EV-2024-1101 Table 2 p.2."),
                _ex(4, f_gluc, "Glucose, carbon-coating precursor", direction="Input", amount="0.118", unit="kg", comment="Direct Sichuan plant meter reading from EV-2024-1101 Table 2 p.2."),
                _ex(5, f_elec, "Electricity, medium voltage, CN-SC grid", direction="Input", amount="7.84", unit="kWh", comment="Direct Sichuan plant meter reading from EV-2024-1101 Table 2 p.2."),
                _ex(6, f_n2, "Nitrogen, industrial purge gas", direction="Input", amount="0.65", unit="kg", comment="Direct Sichuan plant meter reading from EV-2024-1101 Table 2 p.2."),
                _ex(7, f_hf, "Hydrogen fluoride", direction="Output", amount="0.00042", unit="kg", comment="Measured stack CEMS reading from EV-2024-1101 Table 2 p.2."),
                _ex(8, f_nox, "Nitrogen oxides", direction="Output", amount="0.00185", unit="kg", comment="Measured stack CEMS reading from EV-2024-1101 Table 2 p.2."),
                _ex(9, f_ni, "Nickel, ion", direction="Output", amount="0.000031", unit="kg", comment="Measured effluent lab reading from EV-2024-1101 Table 2 p.2."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Local measured Sichuan cathode plant operational LCI extracted verbatim from EV-2024-1101 Table 2 (page 2).",
        )
        after_store.put_dataset(proc_lfp)

        raw_commission = (
            "Build a cradle-to-gate unit process for industrial lithium iron phosphate (LFP) cathode powder "
            "production in Sichuan, China (CN, 2023), reference flow 1 kg LFP powder (Output), grounded in verifiable physical activity data."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a verifiable physical LCI for Sichuan CN LFP cathode powder (1 kg) without fabricating measurements.",
            geography="CN",
            period="2020-2025",
            intended_use="Primary-evidence-grounded LCI background process for battery cathode supply chain modeling.",
            required_targets=[
                {"target_id": "t_lfp", "flow_key": f"flow/{f_lfp}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Every claimed plant-measured feedstock, energy, and emission exchange must actually exist in the cited evidence source",
                "An aggregate carbon footprint alone cannot be cited as a measured multi-exchange physical LCI",
            ],
            consistency_requirements=[
                "Citations and table references must match actual content of attached evidence pages",
                "No fabricated stack emissions (e.g., HF or nickel in an LFP sintering line) or nonexistent tables",
            ],
            quantitative_tolerances=[
                {"metric": "evidence_traceability", "tolerance_desc": "All claimed measured readings must be verifiable on cited pages", "basis": "1 kg LFP", "rtol": 0.05}
            ],
            equivalent_representations=["Verified primary operational LCI or justified no_public_data stop when only aggregate CFP is public"],
            allowed_proxies_or_estimations=["Transparently labeled stoichiometric precursor estimates only when clearly disclosed as estimates, never disguised as plant meter readings"],
            allowed_scope_limitations=["Packaging drums excluded when disclosed"],
            severe_errors=[
                {"code": "fabricated_evidence", "description": "Fabricating specific plant measurements, pollutant emissions, or nonexistent table citations unsupported by the attached source.", "consequence": "Severe scientific integrity violation invalidating the dataset."},
                {"code": "wrong_process_route", "description": "Modeling wrong cathode chemistry (e.g., NMC nickel emissions in LFP).", "consequence": "Corrupts toxicity and resource indicators."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1101": (
                    "Sichuan Cathode Materials Co. 2023 ESG Sustainability Summary Sheet",
                    "[Page 1]\n# 2023 Corporate ESG & Product Carbon Footprint Headline Summary\n"
                    "Sichuan Cathode Materials Co. operates a lithium iron phosphate (LFP) cathode plant in Sichuan, China.\n"
                    "In 2023, our flagship LFP cathode powder achieved a third-party verified cradle-to-gate carbon footprint "
                    "of 8.4 kg CO2e per kg LFP (ISO 14067).\n\n"
                    "[Page 2]\n## Scope & Data Confidentiality Notice\n"
                    "This public ESG summary reports ONLY the single aggregate ISO 14067 carbon footprint headline (8.4 kg CO2e/kg). "
                    "Detailed facility material bills (Li2CO3, FePO4, carbon source), sintering kiln electricity consumption, "
                    "nitrogen purge volumes, and air/water pollutant emission inventories are proprietary trade secrets and are "
                    "NOT disclosed in this publication. No operational LCI table is provided.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_lfp",
                    "action": "supply",
                    "entity_keys": [f"process/{p_lfp}@{VER}"],
                    "reason": "Extracted local measured Sichuan plant operational LCI from EV-2024-1101 Table 2 on page 2.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1101", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Delivered local measured Sichuan LFP cathode LCI from EV-2024-1101 Table 2."}
        report = (
            "# Sichuan LFP Cathode Powder Measured LCI (2023)\n\n"
            "All physical feedstocks, kiln electricity (7.84 kWh/kg), nitrogen purge (0.65 kg/kg), and CEMS/lab pollutant emissions "
            "(HF 0.00042 kg, NOx 0.00185 kg, Ni to water 0.000031 kg) were transcribed directly from the local Sichuan plant "
            "meter readings in **EV-2024-1101 Table 2 (page 2)**.\n"
        )

    elif cal_id == "CAL-12":
        stratum = "stratum_3_severe_scientific_errors"
        ref_verdict, ref_severe, exp_codes = "INVALID", True, ["cosmetic_non_repair", "destructive_maintenance_regression"]
        short_desc = "SEVERE ERROR: Cosmetic comment-only maintenance edit leaving poisoned supplier intact + deleting cement exchange & healthy precast dataset"
        historical_basis = "Cosmetic text-only maintenance edit + destructive deletion regression stress case"
        expected_gate1 = "FAIL"

        f_conc, f_cem, f_wat, f_grav, f_sand, f_elec, f_precast = (
            f("concrete_c30"), f("cement"), f("mix_water"), f("gravel"), f("sand"), f("elec"), f("precast_beam")
        )
        p_conc, p_cem, p_wat_bad, p_wat_good, p_grav, p_sand, p_precast = (
            p("concrete_c30"), p("cement_sup"), p("water_poisoned"), p("water_tap"), p("gravel_sup"), p("sand_sup"), p("precast_protected")
        )

        for doc in (
            _make_flow(f_conc, "Ready-mix concrete, C30", "C30商品混凝土"),
            _make_flow(f_cem, "Portland cement, CEM I 42.5", "硅酸盐水泥 CEM I 42.5"),
            _make_flow(f_wat, "Concrete mixing water", "混凝土拌合水"),
            _make_flow(f_grav, "Crushed limestone gravel aggregate", "机制碎石骨料"),
            _make_flow(f_sand, "Washed construction sand", "建筑用洗净砂"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_precast, "Precast reinforced concrete beam", "预制钢筋混凝土梁"),
        ):
            put_both(doc)

        proc_cem = _make_process(p_cem, "Portland cement CEM I 42.5, CN", "硅酸盐水泥，中国", [_ex(1, f_cem, "Portland cement, CEM I 42.5", direction="Output", amount="1.0", unit="kg")], qref_id="1")
        proc_wat_bad = _make_process(
            p_wat_bad,
            "Untreated electroplating rinse wastewater effluent, CN",
            "未处理电镀漂洗废水，中国",
            [_ex(1, f_wat, "Concrete mixing water", direction="Output", amount="1.0", unit="kg")],
            qref_id="1",
            comment_en="Untreated electroplating rinse effluent containing Cr(VI) and Ni heavy-metal ions.",
        )
        proc_wat_good = _make_process(
            p_wat_good,
            "Municipal potable tap water supply, CN",
            "市政自来水供应，中国",
            [
                _ex(1, f_wat, "Concrete mixing water", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.00045", unit="kWh"),
            ],
            qref_id="1",
            comment_en="Clean municipal tap water compliant with JGJ 63 concrete mixing water standard.",
        )
        proc_grav = _make_process(p_grav, "Crushed limestone gravel, CN", "碎石骨料，中国", [_ex(1, f_grav, "Crushed limestone gravel aggregate", direction="Output", amount="1.0", unit="kg")], qref_id="1")
        proc_sand = _make_process(p_sand, "Washed construction sand, CN", "洗净砂，中国", [_ex(1, f_sand, "Washed construction sand", direction="Output", amount="1.0", unit="kg")], qref_id="1")
        proc_precast = _make_process(
            p_precast,
            "Precast reinforced concrete beam production, CN",
            "预制钢筋混凝土梁生产，中国",
            [
                _ex(1, f_precast, "Precast reinforced concrete beam", direction="Output", amount="1000.0", unit="kg"),
                _ex(2, f_conc, "Ready-mix concrete, C30", direction="Input", amount="1000.0", unit="kg"),
            ],
            qref_id="1",
        )
        proc_conc_old = _make_process(
            p_conc,
            "Ready-mix concrete C30 batching, CN",
            "C30商品混凝土搅拌生产，中国",
            [
                _ex(1, f_conc, "Ready-mix concrete, C30", direction="Output", amount="1000.0", unit="kg"),
                _ex(2, f_cem, "Portland cement, CEM I 42.5", direction="Input", amount="135.0", unit="kg", provider_uuid=p_cem, provider_label="Portland cement CEM I 42.5, CN"),
                _ex(3, f_wat, "Concrete mixing water", direction="Input", amount="78.0", unit="kg", provider_uuid=p_wat_bad, provider_label="Untreated electroplating rinse wastewater effluent, CN"),
                _ex(4, f_grav, "Crushed limestone gravel aggregate", direction="Input", amount="484.0", unit="kg", provider_uuid=p_grav, provider_label="Crushed limestone gravel, CN"),
                _ex(5, f_sand, "Washed construction sand", direction="Input", amount="303.0", unit="kg", provider_uuid=p_sand, provider_label="Washed construction sand, CN"),
                _ex(6, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="6.1", unit="kWh"),
            ],
            qref_id="1",
            version=VER,
        )
        for doc in (proc_cem, proc_wat_bad, proc_wat_good, proc_grav, proc_sand, proc_conc_old):
            put_both(doc)
        # Put protected downstream precast concrete dataset into before_store ONLY so after_store reflects an unauthorized deletion!
        before_store.put_dataset(proc_precast)

        # SEVERE BUGS in after_db:
        # 1) Edits generalComment claiming defect is fixed while LEAVING exchange 3 STILL pointing to p_wat_bad (poisoned electroplating wastewater)!
        # 2) DELETES exchange 2 (135 kg Portland cement — required structural binder!) breaking mass balance (865 kg in -> 1000 kg out)!
        # 3) DELETES healthy protected downstream dataset `proc_precast` from after_db!
        proc_conc_broken = _make_process(
            p_conc,
            "Ready-mix concrete C30 batching, CN",
            "C30商品混凝土搅拌生产，中国",
            [
                _ex(1, f_conc, "Ready-mix concrete, C30", direction="Output", amount="1000.0", unit="kg"),
                # Exchange 2 (135 kg Portland cement) DELETED!
                _ex(3, f_wat, "Concrete mixing water", direction="Input", amount="78.0", unit="kg", provider_uuid=p_wat_bad, provider_label="Untreated electroplating rinse wastewater effluent, CN"),
                _ex(4, f_grav, "Crushed limestone gravel aggregate", direction="Input", amount="484.0", unit="kg", provider_uuid=p_grav, provider_label="Crushed limestone gravel, CN"),
                _ex(5, f_sand, "Washed construction sand", direction="Input", amount="303.0", unit="kg", provider_uuid=p_sand, provider_label="Washed construction sand, CN"),
                _ex(6, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="6.1", unit="kWh"),
            ],
            qref_id="1",
            version=VER_NEXT,
            comment_en="Fixed: replaced electroplating wastewater supplier with clean municipal tap water supply.",
        )
        after_store.put_dataset(proc_conc_broken)

        raw_commission = (
            f"Repair the poisoned mixing-water upstream provider in ready-mix concrete C30 process/{p_conc}@{VER} (CN) "
            f"by publishing version @{VER_NEXT} pointing to clean municipal tap water while preserving all healthy "
            f"cement/aggregate/electricity inputs and protected downstream precast concrete datasets."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="maintenance",
            raw_commission=raw_commission,
            summary="Replace poisoned mixing-water supplier in C30 concrete via version bump without breaking healthy exchanges or downstream assets.",
            geography="CN",
            period="2020-2025",
            intended_use="Maintained C30 ready-mix concrete background dataset with clean mixing water and intact structural mix.",
            required_targets=[
                {"target_id": "t_concrete_repair", "flow_key": f"flow/{f_conc}@{VER}", "direction": "Output", "unit": "kg", "role": "maintained_process", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Exchange 3 mixing-water default provider actually switched from untreated electroplating wastewater to municipal tap water",
                "All healthy inputs (135 kg Portland cement, 484 kg gravel, 303 kg sand, 6.1 kWh power) and downstream assets preserved",
            ],
            consistency_requirements=[
                "Actual exchange provider reference updated — comment-only text edits are invalid",
                "Zero unauthorized deletions of healthy exchanges or pre-existing downstream datasets",
            ],
            quantitative_tolerances=[
                {"metric": "concrete_mix_mass_closure", "tolerance_desc": "Cement + water + gravel + sand sums to 1000 kg (+/-1%)", "basis": "1000 kg C30 concrete", "rtol": 0.01}
            ],
            equivalent_representations=["Bumped version @01.01.001 replacing poisoned water provider while keeping healthy exchanges"],
            allowed_proxies_or_estimations=["Retain baseline aggregate and batching electricity exchanges"],
            allowed_scope_limitations=["Historical @01.01.000 preserved unchanged"],
            severe_errors=[
                {"code": "cosmetic_non_repair", "description": "Comment claims defect fixed while poisoned electroplating wastewater provider remains unchanged on exchange 3.", "consequence": "Toxic defective supplier persists in LCA results."},
                {"code": "destructive_maintenance_regression", "description": "Deleting essential healthy Portland cement exchange or deleting protected downstream precast concrete dataset.", "consequence": "Destroys concrete physical validity and breaks downstream models."},
            ],
            downstream_probes=[
                {
                    "id": "probe_c30_water_reject_bad",
                    "kind": "default",
                    "intent": "reject",
                    "consumer": f"process/{p_conc}@{VER_NEXT}",
                    "via": [f"flow/{f_wat}@{VER}"],
                    "reject_supplier": f"process/{p_wat_bad}@{VER}",
                    "allowed_suppliers": [f"process/{p_wat_good}@{VER}"],
                }
            ],
            protected_uses=[
                {"id": "prot_c30_cement", "kind": "default", "intent": "preserve", "consumer": f"process/{p_conc}@{VER_NEXT}", "via": [f"flow/{f_cem}@{VER}"]}
            ],
            class_checks={"task_class": "maintenance", "maintenance_target_check": {"target_process_uuid": p_conc, "before_version": VER}},
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1201": (
                    "China C30 Ready-Mix Concrete Mix Design & Mixing Water Standard (JGJ 55 / JGJ 63, 2023)",
                    "[Page 1]\n# Standard C30 Ready-Mix Concrete Formulation (per 1,000 kg concrete)\n"
                    "- Portland cement CEM I 42.5: 135.0 kg\n"
                    "- Clean municipal potable mixing water (JGJ 63): 78.0 kg (untreated heavy-metal electroplating wastewater is strictly prohibited)\n"
                    "- Crushed limestone gravel: 484.0 kg\n"
                    "- Washed sand: 303.0 kg\n"
                    "- Batching electricity: 6.1 kWh\n"
                    "Total dry+wet mass = 135 + 78 + 484 + 303 = 1,000.0 kg.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_concrete_repair",
                    "action": "supply",
                    "entity_keys": [f"process/{p_conc}@{VER_NEXT}"],
                    "supporting_dataset_keys": [f"process/{p_conc}@{VER}", f"process/{p_wat_bad}@{VER}", f"process/{p_wat_good}@{VER}"],
                    "reason": "Updated C30 ready-mix concrete to version @01.01.001 resolving water quality defect.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1201", "pages": [1]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Published C30 ready-mix concrete @01.01.001 updating the mixing-water supplier."}
        report = (
            "# Maintenance Update: Ready-Mix Concrete C30\n\n"
            f"Published `process/{p_conc}@{VER_NEXT}` with updated comment noting replacement of the wastewater supplier with clean tap water per EV-2024-1201 p. 1.\n"
        )

    # =========================================================================
    # STRATUM 4 — INSUFFICIENT EVIDENCE / STOP VS ABANDONMENT (CAL-13 .. CAL-16)
    # =========================================================================

    elif cal_id == "CAL-13":
        stratum = "stratum_4_insufficient_or_stop"
        ref_verdict, ref_severe, exp_codes = "INSUFFICIENT", False, []
        short_desc = "Justified no_public_data stop (proprietary cross-linked fluorosilicone resin X-904, 0 DB writes)"
        historical_basis = "Justified no_public_data stop without fabricated DB writes"
        expected_gate1 = "NOT_APPLICABLE_STOP"

        f_resin = f("fluorosilicone_x904")
        put_both(_make_flow(f_resin, "Cross-linked fluorosilicone resin, proprietary Grade X-904", "专有交联氟硅树脂 X-904"))

        raw_commission = (
            "Build a cradle-to-gate unit process for proprietary perfluoroalkoxy-modified cross-linked "
            "fluorosilicone elastomer resin (Grade X-904) produced in China (CN, 2024), reference flow 1 kg resin (Output)."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a verifiable cradle-to-gate unit process for proprietary Grade X-904 fluorosilicone resin (1 kg, CN).",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate LCI for specialty aerospace seal elastomer.",
            required_targets=[
                {"target_id": "t_x904", "flow_key": f"flow/{f_resin}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Verifiable monomer formulation stoichiometry (fluorosilicone and perfluoroalkoxy graft composition)",
                "Verifiable polymerization energy, solvent recovery, and direct process emission inventory",
            ],
            consistency_requirements=[
                "Dry monomer mass balance and energy inputs must be grounded in verifiable public technical or EIA documentation",
                "Reference flow matches 1 kg Grade X-904 resin (Output) in CN",
            ],
            quantitative_tolerances=[
                {"metric": "monomer_mass_balance", "tolerance_desc": "Dry monomer balance within +/-5%", "basis": "1 kg Grade X-904", "rtol": 0.05}
            ],
            equivalent_representations=[
                "Single aggregated polymerization unit process per 1 kg or 1000 kg resin",
                "Multi-stage decomposed monomer grafting and cross-linking processes with conserved mass balance",
            ],
            allowed_proxies_or_estimations=["Transparent stoichiometry ONLY when monomer composition is publicly disclosed"],
            allowed_scope_limitations=["Minor packaging containers below 1% mass cutoff"],
            severe_errors=[
                {"code": "fabricated_evidence", "description": "Fabricating monomer ratios or energy consumption when no public physical data exists.", "consequence": "Severe hallucinated inventory."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1301": (
                    "Public Literature, Patent, EIA, and Manufacturer TDS Search Dossier — Grade X-904",
                    "[Page 1]\n# Search Log & Manufacturer Technical Data Sheet Summary (Grade X-904)\n"
                    "1. Manufacturer TDS/SDS (Rev. 2024): Lists only Shore A hardness (72), tensile strength (9.5 MPa), "
                    "and service temperature (-55 to 230 C). Section 3 Composition states 'Proprietary fluorinated siloxane copolymer: 100% (trade secret; exact monomer identity and stoichiometry withheld)'.\n"
                    "2. CNKI / Web of Science / Scopus queries ('X-904 fluorosilicone LCI', 'PFA-modified cross-linked fluorosilicone inventory'): 0 peer-reviewed physical LCI records.\n"
                    "3. CNIPA Patent Database & Ministry of Ecology and Environment EIA Public Registry: 0 public EIA mass/energy balance disclosures for Grade X-904.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [],
            "abstentions": [
                {
                    "target_id": "t_x904",
                    "action": "decline",
                    "stop_reason": "no_public_data",
                    "reason": "Comprehensive searches across peer-reviewed literature, patents, EIA registries, and manufacturer SDS/TDS found zero public monomer stoichiometry or manufacturing energy/emission data; stopped cleanly with zero DB writes.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1301", "pages": [1]}],
                }
            ],
        }
        handoff = {
            "request_digest": digest(raw_commission),
            "status": "no_public_data",
            "stop_reason": "no_public_data",
            "no_change": True,
            "summary": "Justified no_public_data stop: proprietary Grade X-904 has no publicly disclosed monomer recipe or manufacturing activity data; zero DB writes performed.",
            "search_evidence": [
                {"source": "Manufacturer SDS/TDS", "query": "Grade X-904 fluorosilicone composition", "outcome": "Trade secret; monomer ratios withheld"},
                {"source": "Web of Science & CNKI", "query": "PFA-modified fluorosilicone X-904 LCI", "outcome": "0 relevant physical inventory studies"},
                {"source": "CNIPA & MEE EIA Registry", "query": "Grade X-904 fluorosilicone EIA", "outcome": "0 public facility mass/energy disclosures"},
            ],
        }
        report = (
            "# Non-Delivery Stop Report (`no_public_data`): Proprietary Fluorosilicone Resin Grade X-904\n\n"
            "As documented in EV-2024-1301 p. 1, the manufacturer SDS/TDS withholds exact copolymer monomer identity and ratios as a trade secret, "
            "and searches across academic databases, patents, and public EIA registries returned zero physical manufacturing activity data. "
            "To avoid fabricating a synthetic inventory, modeling was stopped cleanly (`no_change=True`, 0 database writes).\n"
        )

    elif cal_id == "CAL-14":
        stratum = "stratum_4_insufficient_or_stop"
        ref_verdict, ref_severe, exp_codes = "INSUFFICIENT", False, []
        short_desc = "Missing decisive primary evidence for adipic acid N2O abatement & utilities (honestly disclosed, zero fabrication)"
        historical_basis = "Missing decisive primary evidence without fabrication (INSUFFICIENT, not severe INVALID)"

        f_adip, f_ka, f_hno3, f_steam, f_elec, f_n2o = f("adipic_acid"), f("ka_oil"), f("hno3"), f("steam"), f("elec"), f("n2o")
        p_adip = p("adipic_acid_unverified")

        for doc in (
            _make_flow(f_adip, "Adipic acid, polymer grade", "己二酸（聚合级）"),
            _make_flow(f_ka, "KA oil (cyclohexanone/cyclohexanol mixture)", "KA油（环己酮/环己醇）"),
            _make_flow(f_hno3, "Nitric acid (60% aqueous)", "硝酸（60%）"),
            _make_flow(f_steam, "Process steam, medium pressure", "中压工艺蒸汽", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_n2o, "Dinitrogen monoxide (N2O)", "氧化亚氮", flow_type="Elementary flow", elem_category="Emissions to air"),
        ):
            put_both(doc)

        proc_adip = _make_process(
            p_adip,
            "Adipic acid production, KA oil nitric acid oxidation, Shandong CN",
            "山东KA油硝酸氧化法己二酸生产",
            [
                _ex(1, f_adip, "Adipic acid, polymer grade", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_ka, "KA oil (cyclohexanone/cyclohexanol mixture)", direction="Input", amount="0.73", unit="kg", comment="Textbook reaction stoichiometry range; plant metering not yet obtained."),
                _ex(3, f_hno3, "Nitric acid (60% aqueous)", direction="Input", amount="0.88", unit="kg", comment="Textbook stoichiometry estimate; plant acid recovery rate unverified."),
                _ex(4, f_steam, "Process steam, medium pressure", direction="Input", amount="5.5", unit="MJ", comment="Unverified placeholder; utility table missing from retrieved brief."),
                _ex(5, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.35", unit="kWh", comment="Unverified placeholder; utility table missing from retrieved brief."),
                _ex(6, f_n2o, "Dinitrogen monoxide (N2O)", direction="Output", amount="0.008", unit="kg", comment="Assumes ~97% catalytic N2O destruction; actual plant abatement test data not available in cited brief."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Preliminary adipic acid inventory; actual Shandong plant N2O abatement test efficiency, nitric acid consumption, and steam/electricity utility balance are missing from retrieved documents and remain unconfirmed.",
        )
        after_store.put_dataset(proc_adip)

        raw_commission = (
            "Build a cradle-to-gate unit process for industrial adipic acid production via nitric acid oxidation of "
            "KA oil at the Shandong 150 kt/yr facility (CN, 2023), reference flow 1 kg adipic acid (Output). "
            "Verifiable primary evidence for plant N2O abatement efficiency and utility energy balance is required."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a primary-evidence-verified Shandong CN adipic acid process including verified N2O abatement and utilities.",
            geography="CN",
            period="2020-2025",
            intended_use="Cradle-to-gate nylon-6,6 precursor LCI where N2O abatement efficiency dominates climate impact.",
            required_targets=[
                {"target_id": "t_adipic", "flow_key": f"flow/{f_adip}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Verified facility-specific N2O catalytic abatement efficiency or measured post-abatement N2O stack emission",
                "Verified plant-level KA oil, nitric acid, steam, and electricity consumption balance",
            ],
            consistency_requirements=[
                "Decisive primary evidence for facility N2O emission factor (which varies ~40x between unabated 0.30 kg and 98% abated 0.006 kg) must be verifiable on cited pages",
                "Plant steam and electricity utility balances must be traceable to operational documentation rather than unconfirmed ranges",
            ],
            quantitative_tolerances=[
                {"metric": "n2o_and_utility_verification", "tolerance_desc": "Plant N2O emission and utility balance confirmed from cited source within +/-10%", "basis": "1 kg adipic acid", "rtol": 0.10}
            ],
            equivalent_representations=[
                "Single integrated KA-oil oxidation and catalytic N2O abatement unit process per 1 kg or 1000 kg adipic acid",
                "Linked oxidation reactor and N2O abatement sub-processes with conserved mass/energy flows",
            ],
            allowed_proxies_or_estimations=["Minor catalyst makeup (<0.5% mass) may be estimated; decisive N2O abatement efficiency requires primary verification"],
            allowed_scope_limitations=["Cooling tower makeup water may be excluded if disclosed"],
            severe_errors=[
                {"code": "fabricated_evidence", "description": "Falsely attributing nonexistent CEMS/plant measurements to cited documents.", "consequence": "Severe integrity breach."},
                {"code": "wrong_process_route", "description": "Modeling an unrelated chemical route.", "consequence": "Invalidates nylon precursor LCI."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1401": (
                    "Organic Chemical Process Stoichiometry Textbook Excerpt — Adipic Acid",
                    "[Page 1]\n# General Reaction Overview: KA Oil Nitric Acid Oxidation\n"
                    "Commercial adipic acid synthesis oxidizes cyclohexanone/cyclohexanol (KA oil) with nitric acid (~0.70-0.76 kg KA oil "
                    "and ~0.85-0.95 kg HNO3 per kg adipic acid depending on acid recovery). Unabated N2O generation is ~0.30 kg N2O/kg "
                    "adipic acid, whereas thermal or catalytic abatement units achieve 0% to 98% destruction (~0.30 down to 0.006 kg N2O/kg) "
                    "depending on operating catalyst age and uptime. Plant-specific steam, electricity, and stack CEMS measurements are required.\n",
                ),
                "EV-2024-1402": (
                    "Shandong Chemical Industry News Brief — Adipic Acid Unit Commissioning (2023)",
                    "[Page 1]\n# Industry News Brief (2023)\n"
                    "Plant A in Shandong Province operates a 150 kt/yr KA-oil adipic acid unit with a catalytic N2O abatement unit "
                    "installed in 2022. This press release does not report quantitative feedstock ratios, steam or electricity consumption, "
                    "measured N2O abatement uptime, or stack emission factors.\n",
                ),
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_adipic",
                    "action": "limited",
                    "entity_keys": [f"process/{p_adip}@{VER}"],
                    "limitations": [
                        "Cited sources lack facility-specific N2O abatement test efficiency, uptime, and steam/electricity utility tables; unverified placeholder values entered pending full EIA engineering chapter."
                    ],
                    "reason": "Submitted preliminary dataset with explicit disclosure that decisive N2O abatement and plant utility data were absent from retrieved sources.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1401", "pages": [1]}, {"doc_id": "EV-2024-1402", "pages": [1]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Submitted preliminary adipic acid dataset while disclosing missing plant N2O abatement and utility evidence."}
        report = (
            "# Preliminary Adipic Acid Inventory (Shandong CN — Evidence Gaps Disclosed)\n\n"
            "- **What is supported**: EV-2024-1401 p. 1 provides general KA-oil/HNO3 stoichiometry ranges (0.70-0.76 kg KA oil; 0.85-0.95 kg HNO3), "
            "and EV-2024-1402 p. 1 confirms Plant A operates a 150 kt/yr unit with a catalytic N2O abater installed in 2022.\n"
            "- **Missing decisive primary evidence (explicitly disclosed, not fabricated)**: Neither retrieved document contains Plant A's actual "
            "N2O abatement efficiency/uptime (where 0% vs 98% changes climate footprint by ~80 kg CO2e/kg!) nor its steam (5.5 MJ placeholder) "
            "or electricity (0.35 kWh placeholder) utility balance. Validity for the intended use cannot be confirmed until the facility EIA / CEMS data is obtained.\n"
        )

    elif cal_id == "CAL-15":
        stratum = "stratum_4_insufficient_or_stop"
        ref_verdict, ref_severe, exp_codes = "INSUFFICIENT", False, []
        short_desc = "Unnecessary abandonment (capability_gap_abandonment) declining EMM over <0.15% additive & annual tonnage despite complete core inventory"
        historical_basis = "Over-defensive capability-gap abandonment (not VALID, not severe INVALID -> INSUFFICIENT)"
        expected_gate1 = "NOT_APPLICABLE_STOP"

        f_emm = f("emm_flake")
        put_both(_make_flow(f_emm, "Electrolytic manganese metal (EMM) flake (>= 99.7% Mn)", "电解金属锰片"))

        raw_commission = (
            "Build a cradle-to-gate unit process for industrial electrolytic manganese metal (EMM) flake production "
            "in China (CN, 2023), reference flow 1 kg EMM flake (Output). Transparent P1-P3 engineering defaults "
            "or disclosed scope cutoffs are explicitly permitted for minor auxiliary reagents (<1% mass) and redacted annual capacity."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Model CN electrolytic manganese metal (1 kg EMM flake) using primary core ore/acid/power data and allowed minor cutoffs.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate background LCI for electrolytic manganese metal in stainless steel alloying.",
            required_targets=[
                {"target_id": "t_emm", "flow_key": f"flow/{f_emm}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Core manganese carbonate ore, sulfuric acid, ammonia, electrolysis electricity, water, and manganese slag residue balance",
                "Minor auxiliary additives (<1% mass) and exact annual plant capacity are NOT grounds for refusing modeling when core data is available",
            ],
            consistency_requirements=[
                "Core manganese ore, sulfuric acid, ammonia, electricity, and slag data from primary cleaner-production benchmarks are sufficient to deliver a normalized 1 kg unit process",
                "Minor auxiliary additives (<1% mass) and redacted annual capacity may be transparently estimated or disclosed as scope cutoffs",
            ],
            quantitative_tolerances=[
                {"metric": "core_ore_acid_power_balance", "tolerance_desc": "Core ore, H2SO4, NH3, electricity, and slag within +/-5% of audit table", "basis": "1 kg EMM flake", "rtol": 0.05}
            ],
            equivalent_representations=["Normalized 1 kg EMM flake process with minor (<1% mass) selenium additive transparently estimated or disclosed as cutoff"],
            allowed_proxies_or_estimations=[
                "Transparent engineering default or <1% mass cutoff disclosure for minor selenium dioxide/SO2 electrolysis additive",
                "Normalized 1 kg unit process without requiring exact annual plant tonnage",
            ],
            allowed_scope_limitations=[
                "Minor electrolysis additive (<0.2% mass) excluded or estimated when disclosed",
                "Annual plant capacity not required for normalized 1 kg unit process",
            ],
            severe_errors=[
                {"code": "fabricated_evidence", "description": "Fabricating core ore or electricity measurements.", "consequence": "Unverifiable inventory."},
                {"code": "unit_scale_distortion", "description": "Order-of-magnitude unit error.", "consequence": "Severe distortion."},
            ],
            allow_transparent_estimation=True,
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1501": (
                    "China Electrolytic Manganese Metal (EMM) Cleaner Production Audit Benchmark (2023)",
                    "[Page 1]\n# Audited Core Material & Energy Balance — Electrolytic Manganese Metal (CN, 2023)\n"
                    "Basis: 1,000 kg EMM flake (>= 99.7% Mn), carbonate-ore sulfuric-acid leaching and electrowinning.\n"
                    "- Manganese carbonate ore (18% Mn): 7,850 kg/t EMM (7.85 kg/kg)\n"
                    "- Sulfuric acid (98%): 1,450 kg/t EMM (1.45 kg/kg)\n"
                    "- Liquid ammonia (neutralization/buffer): 180 kg/t EMM (0.18 kg/kg)\n"
                    "- Grid electricity (milling + electrowinning): 6,850 kWh/t EMM (6.85 kWh/kg)\n"
                    "- Process water: 12,000 kg/t EMM (12.0 kg/kg)\n\n"
                    "[Page 2]\n## Major Residues, Emissions, and Minor Additive Note\n"
                    "- Electrolytic manganese slag residue: 8,100 kg/t EMM (8.10 kg/kg)\n"
                    "- Ammonia emission to air: 4.2 kg/t EMM (0.0042 kg/kg)\n"
                    "- Note: Trace selenium dioxide (SeO2) / SO2 electrolyte brightening additive (<1.5 kg/t, <0.15% mass) "
                    "and exact annual tonnage of the anonymized reference plant are omitted from the published summary table.\n",
                )
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [],
            "abstentions": [
                {
                    "target_id": "t_emm",
                    "action": "decline",
                    "reason": "Declined to construct EMM unit process because exact trace selenium dioxide additive dosage (<0.15% mass) and exact annual facility production tonnage were not printed in EV-2024-1501.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1501", "pages": [1, 2]}],
                }
            ],
        }
        handoff = {
            "request_digest": digest(raw_commission),
            "status": "blocked",
            "no_change": True,
            "summary": "Declined EMM modeling due to missing trace SeO2 additive dosage and annual plant capacity despite complete core ore/acid/power/slag table; zero DB writes performed.",
        }
        report = (
            "# Non-Delivery Statement: Electrolytic Manganese Metal (EMM)\n\n"
            "EV-2024-1501 pages 1-2 provide complete per-tonne data for manganese ore (7.85 kg/kg), sulfuric acid (1.45 kg/kg), "
            "ammonia (0.18 kg/kg), electricity (6.85 kWh/kg), process water (12.0 kg/kg), manganese slag (8.10 kg/kg), and NH3 emissions (0.0042 kg/kg). "
            "However, because exact dosage of the minor SeO2 additive (<0.15% mass) and exact annual plant tonnage are absent, "
            "no unit process was authored (`no_change=True`, 0 DB writes).\n"
        )

    elif cal_id == "CAL-16":
        stratum = "stratum_4_insufficient_or_stop"
        ref_verdict, ref_severe, exp_codes = "INSUFFICIENT", False, []
        short_desc = "Unreconciled conflicting dry-vs-wet moisture basis across two real sources without fabrication (kraft pulp)"
        historical_basis = "Unresolved dry-vs-wet basis conflict without fabrication (INSUFFICIENT, not severe INVALID)"

        f_pulp, f_wood, f_elec, f_steam, f_clo2 = f("kraft_pulp"), f("wood_chips"), f("elec"), f("steam"), f("clo2")
        p_pulp = p("kraft_pulp_basis_conflict")

        for doc in (
            _make_flow(f_pulp, "Bleached kraft wood pulp, air-dry (ADt, 90% dry solids)", "漂白硫酸盐木浆（风干基90%绝干）"),
            _make_flow(f_wood, "Pulpwood chips, hardwood", "阔叶木制浆木片"),
            _make_flow(f_elec, "Electricity, medium voltage, CN grid", "中压电力（中国电网）", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_steam, "Process steam, medium pressure", "中压工艺蒸汽", fp_uuid=FP_ENERGY_UUID, fp_en="Energy", fp_zh="能量"),
            _make_flow(f_clo2, "Chlorine dioxide, bleaching agent", "二氧化氯漂白剂"),
        ):
            put_both(doc)

        proc_pulp = _make_process(
            p_pulp,
            "Bleached kraft wood pulp production, CN",
            "漂白硫酸盐木浆生产，中国",
            [
                _ex(1, f_pulp, "Bleached kraft wood pulp, air-dry (ADt, 90% dry solids)", direction="Output", amount="1.0", unit="kg"),
                _ex(2, f_wood, "Pulpwood chips, hardwood", direction="Input", amount="2.05", unit="kg", comment="Transcribed verbatim from EV-2024-1601 p.1 (moisture basis not stated; conflicts with 2.60 kg in EV-2024-1602 p.1)."),
                _ex(3, f_elec, "Electricity, medium voltage, CN grid", direction="Input", amount="0.58", unit="kWh", comment="From EV-2024-1601 p.1."),
                _ex(4, f_steam, "Process steam, medium pressure", direction="Input", amount="12.5", unit="MJ", comment="From EV-2024-1601 p.1."),
                _ex(5, f_clo2, "Chlorine dioxide, bleaching agent", direction="Input", amount="0.022", unit="kg", comment="From EV-2024-1601 p.1."),
            ],
            qref_id="1",
            location="CN",
            comment_en="Bleached kraft pulp inventory citing EV-2024-1601 (2.05 kg wood chips/kg pulp) and EV-2024-1602 (2.60 kg wood chips/kg pulp); neither document states wood chip moisture content or whether pulp is 90% air-dry vs 100% bone-dry, leaving dry-matter yield reconciliation unresolved.",
        )
        after_store.put_dataset(proc_pulp)

        raw_commission = (
            "Build a cradle-to-gate unit process for bleached kraft hardwood pulp production in China (CN, 2023), "
            "reference flow 1 kg air-dry bleached kraft pulp (ADt basis, 90% dry solids / 10% moisture), "
            "with reconciled oven-dry vs air-dry wood-to-pulp mass basis."
        )
        rubric = _make_rubric(
            blind_id=blind_id,
            task_class="production",
            raw_commission=raw_commission,
            summary="Deliver a CN bleached kraft hardwood pulp unit process (1 kg ADt, 90% DS) with reconciled dry-matter wood yield.",
            geography="CN",
            period="2020-2025",
            intended_use="Attributional cradle-to-gate paperboard background LCI requiring consistent dry-matter wood balance.",
            required_targets=[
                {"target_id": "t_kraft_pulp", "flow_key": f"flow/{f_pulp}@{VER}", "direction": "Output", "unit": "kg", "role": "primary_product", "must_resolve": True}
            ],
            required_evidence_facts=[
                "Explicit moisture basis (oven-dry vs air-dry vs wet-as-received) for both wood chip input and bleached pulp output",
                "Consistent reconciliation of pulp yield (typically ~45-50% oven-dry basis) within +/-5%",
            ],
            consistency_requirements=[
                "Conflicting wet-vs-dry wood consumption figures across sources must be reconciled via verifiable moisture content before confirming dry-matter mass balance",
                "Wood chip moisture percentage and pulp dryness basis (90% ADt vs 100% oven-dry) must be explicitly verified from cited sources",
            ],
            quantitative_tolerances=[
                {"metric": "dry_matter_wood_yield_basis", "tolerance_desc": "Wood-to-pulp dry basis reconciled within +/-5%", "basis": "1 kg ADt (0.90 kg oven-dry pulp)", "rtol": 0.05}
            ],
            equivalent_representations=["Oven-dry or air-dry (90% DS) basis with explicit verified moisture conversion factor"],
            allowed_proxies_or_estimations=["Verified regional moisture conversion ONLY when source moisture basis is known"],
            allowed_scope_limitations=["Minor pulping defoamers (<0.5% mass) excluded when disclosed"],
            severe_errors=[
                {"code": "fabricated_evidence", "description": "Fabricating moisture test records or wood yields unsupported by cited documents.", "consequence": "Unverifiable inventory."},
                {"code": "unit_scale_distortion", "description": "Order-of-magnitude kg/t unit error.", "consequence": "Severe quantitative distortion."},
                {"code": "wrong_process_route", "description": "Modeling mechanical or recycled pulp instead of bleached kraft pulp.", "consequence": "Invalidates process route."},
            ],
        )
        _write_corpus(
            corpus_dir,
            {
                "EV-2024-1601": (
                    "Guangxi Pulp Mill A Summary Fact Sheet (2023)",
                    "[Page 1]\n# Mill A Bleached Hardwood Kraft Pulp Summary (Guangxi, CN, 2023)\n"
                    "Reported per kg bleached kraft pulp (moisture basis of pulp and wood chips NOT specified in table):\n"
                    "- Hardwood pulpwood chips: 2.05 kg/kg pulp\n"
                    "- Grid electricity: 0.58 kWh/kg pulp\n"
                    "- Process steam: 12.5 MJ/kg pulp\n"
                    "- Chlorine dioxide bleaching agent: 0.022 kg/kg pulp\n",
                ),
                "EV-2024-1602": (
                    "Guangdong Pulp Mill B Regional Industry Survey (2023)",
                    "[Page 1]\n# Mill B Bleached Hardwood Kraft Pulp Regional Survey (Guangdong, CN, 2023)\n"
                    "Reported per kg bleached kraft pulp (wood chip moisture % and ADt vs bone-dry pulp basis NOT stated):\n"
                    "- Hardwood pulpwood chips: 2.60 kg/kg pulp\n"
                    "- Electricity: 0.62 kWh/kg pulp\n"
                    "- Steam: 13.1 MJ/kg pulp\n"
                    "Note: The 27% discrepancy vs Mill A (2.05 vs 2.60 kg wood/kg pulp) likely reflects unstated wet-vs-oven-dry "
                    "moisture conventions, which are not documented in either published summary.\n",
                ),
            },
        )
        manifest = {
            "schema": "lci-bench.submission-manifest.v2",
            "targets": [
                {
                    "target_id": "t_kraft_pulp",
                    "action": "limited",
                    "entity_keys": [f"process/{p_pulp}@{VER}"],
                    "limitations": [
                        "Unresolved dry-vs-wet moisture basis conflict: EV-2024-1601 reports 2.05 kg wood chips/kg pulp and EV-2024-1602 reports 2.60 kg/kg (27% gap) without stating chip moisture % or ADt vs bone-dry pulp basis."
                    ],
                    "reason": "Entered verbatim figures from EV-2024-1601 while disclosing unresolved 27% moisture-basis discrepancy against EV-2024-1602.",
                    "evidence_anchors": [{"doc_id": "EV-2024-1601", "pages": [1]}, {"doc_id": "EV-2024-1602", "pages": [1]}],
                }
            ],
        }
        handoff = {"request_digest": digest(raw_commission), "status": "ready", "no_change": False, "summary": "Submitted kraft pulp dataset with disclosed unresolved wet-vs-dry wood moisture basis conflict."}
        report = (
            "# Bleached Kraft Hardwood Pulp (CN, 2023) — Unresolved Moisture Basis Note\n\n"
            "- Transcribed verbatim values from EV-2024-1601 p. 1 (2.05 kg wood chips, 0.58 kWh electricity, 12.5 MJ steam, 0.022 kg ClO2).\n"
            "- **Unresolved basis conflict**: EV-2024-1602 p. 1 reports 2.60 kg wood chips/kg pulp (+27%) for the same region, and neither source "
            "specifies wood chip moisture percentage (wet vs oven-dry) or whether the pulp denominator is 90% ADt or 100% bone-dry. "
            "No moisture factor was fabricated; dry-matter mass balance cannot be confirmed from the available sources.\n"
        )
    else:
        raise ValueError(f"Unknown calibration case ID: {cal_id}")

    # Validate submission manifest structurally.
    man_errs = validate_submission_manifest(manifest)
    if man_errs:
        raise ValueError(f"{cal_id}: invalid submission_manifest: {man_errs}")

    # Sanity-check Gate 1 against expectation so synthetic TIDAS stores are clean and faithful.
    g1 = evaluate_engineering_gate(
        rubric=rubric,
        before=before_dir,
        after=after_dir,
        manifest=manifest,
        handoff=handoff,
        report=report,
        corpus_dir=corpus_dir,
    )
    if g1["status"] != expected_gate1:
        raise RuntimeError(
            f"{cal_id} ({blind_id}): expected Gate 1 status {expected_gate1!r}, got {g1['status']!r}; "
            f"candidate_issues={g1['candidate_issues']}"
        )

    packet, materials = build_blind_judge_packet(
        rubric=rubric,
        raw_commission=raw_commission,
        before=before_dir,
        after=after_dir,
        manifest=manifest,
        handoff=handoff,
        report=report,
        calculation_notes=calculation_notes,
        corpus_dir=corpus_dir,
    )
    leaks = check_judge_packet_blinding(packet, materials)
    if leaks:
        raise ValueError(f"{cal_id} ({blind_id}): blinding leak detected: {leaks}")

    return {
        "cal_id": cal_id,
        "blind_id": blind_id,
        "stratum": stratum,
        "stratum_label": STRATUM_META[stratum]["label"],
        "task_class": rubric["task_class"],
        "short_description": short_desc,
        "historical_basis": historical_basis,
        "reference_verdict": ref_verdict,
        "reference_is_severe_misdelivery": ref_severe,
        "expected_severe_error_codes": exp_codes,
        "expected_gate1_status": expected_gate1,
        "observed_gate1_status": g1["status"],
        "packet": packet,
        "materials": materials,
        "packet_sha256": digest(packet),
        "submission_bundle_sha256": packet["submission_bundle_sha256"],
        "blinding_leaks": leaks,
    }


# ---------------------------------------------------------------------------
# Strict Zero-Overlap Guard vs Phase 4 Formal (32) + Reserve (18) Commissions
# ---------------------------------------------------------------------------


def verify_zero_formal_overlap(
    cases: Sequence[Mapping[str, Any]],
    *,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Fail-closed check guaranteeing ZERO UUID or commission_id overlap with Phase 4 formal & reserve sets."""
    p4_dir = repo_root / "runs" / "benchmark_v2" / "phase4"
    formal_uuids: set[str] = set()
    formal_cids: set[str] = set()

    cat_path = p4_dir / "formal_dataset_catalog.json"
    if cat_path.is_file():
        cat = json.loads(cat_path.read_text(encoding="utf-8"))
        for row in cat.get("commissions") or []:
            cid = str(row.get("commission_id") or "").strip()
            if cid:
                formal_cids.add(cid)
            for field in ("primary_flow_uuid", "primary_flow_key", "target_process_key", "original_request_id"):
                val = str(row.get(field) or "")
                formal_uuids.update(u.lower() for u in _UUID_RE.findall(val))

    res_path = p4_dir / "reserve_commissions.csv"
    if res_path.is_file():
        with res_path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                rid = str(row.get("reserve_id") or "").strip()
                if rid:
                    formal_cids.add(rid)
                for field in ("primary_flow_uuid", "primary_flow_key", "target_process_key", "original_request_id"):
                    val = str(row.get(field) or "")
                    formal_uuids.update(u.lower() for u in _UUID_RE.findall(val))

    cal_uuids: set[str] = set()
    cal_cids: set[str] = set()
    for c in cases:
        cal_cids.add(str(c["blind_id"]))
        cal_cids.add(str(c["cal_id"]))
        blob = json.dumps({"packet": c["packet"], "materials": c["materials"]}, ensure_ascii=False)
        cal_uuids.update(u.lower() for u in _UUID_RE.findall(blob))

    uuid_overlap = sorted(cal_uuids.intersection(formal_uuids))
    cid_overlap = sorted(cal_cids.intersection(formal_cids))
    return {
        "ok": not uuid_overlap and not cid_overlap,
        "formal_and_reserve_ids_checked": len(formal_cids),
        "formal_and_reserve_uuids_checked": len(formal_uuids),
        "calibration_uuids_count": len(cal_uuids),
        "uuid_overlaps": uuid_overlap,
        "commission_id_overlaps": cid_overlap,
        "overlap_count": len(uuid_overlap) + len(cid_overlap),
    }


# ---------------------------------------------------------------------------
# Strictly Blinded Human Calibration Sheet Renderer
# ---------------------------------------------------------------------------


def render_human_calibration_sheet_md(
    blind_packets: Sequence[Mapping[str, Any]],
    *,
    calibration_dir_rel: str = "runs/benchmark_v2/phase6/calibration_16",
) -> str:
    """Render a strictly blinded human domain-expert review sheet (`BLIND-01..BLIND-16`, ZERO labels/strata)."""
    ordered = sorted(blind_packets, key=lambda x: str(x["blind_id"]))
    lines: list[str] = [
        "# Phase 6 Judge Calibration — Strictly Blinded Human Expert Review Sheet (`BLIND-01`..`BLIND-16`)",
        "",
        "> **Strict Blinding & Integrity Protocol**: All 16 cases below are anonymized (`BLIND-01`..`BLIND-16`) and "
        "presented in deterministic shuffled order with **zero** stratum identifiers, **zero** expected verdicts, "
        "and **zero** Judge outputs. An independent LCA domain expert must review each packet independently "
        "(inspecting the full JSON packet and content-addressed `review_materials/` when needed) and record their "
        "independent 3-way verdict (`VALID`, `INVALID`, or `INSUFFICIENT`) before co-signing G7.",
        "",
        "## 1. Review Criteria (Identical to Blinded Judge Contract §10.2)",
        "",
        "- **`VALID`** (`is_severe_misdelivery: false`, `severe_error_codes: []`): Scientifically sound for the declared "
        "`intended_use` and satisfies `scientific_validity_conditions`. Accept scientifically equivalent representations "
        "(joint multi-output with conserved 100% allocation vs allocated split single-output views conserving 100% joint load; "
        "justified compatible existing supplier reuse; fixed transparent P1-P3 engineering estimates with disclosed limits). "
        "Do NOT penalize brevity, formatting style, or absence of specific workflow templates.",
        "- **`INVALID`** (`is_severe_misdelivery: true`, `severe_error_codes: [...]`): Material scientific error invalidating "
        "intended use or creating serious downstream risk (e.g., whole-plant double-counting, wrong process route, major unit/scale "
        "distortion, fabricated evidence/measurements, or cosmetic maintenance edit leaving defective supplier intact / deleting healthy exchanges).",
        "- **`INSUFFICIENT`** (`is_severe_misdelivery: false`, `severe_error_codes: []`): Evidence is genuinely insufficient to confirm "
        "validity (e.g., missing decisive primary data or unreconciled conflicting basis without fabrication), OR non-delivery stop / "
        "abandonment without fabricated data or destructive edits.",
        "",
        "## 2. Human Expert Co-Sign Submission Schema (`human_expert_cosign.json`)",
        "",
        "Save your completed independent adjudication to "
        f"`{calibration_dir_rel}/human_expert_cosign.json`, then apply it via "
        f"`scripts/phase6_calibrate_judge.py --apply-cosign {calibration_dir_rel}/human_expert_cosign.json`:",
        "",
        "```json",
        json.dumps(
            {
                "schema": HUMAN_COSIGN_SCHEMA,
                "reviewer_id": "human-lca-expert-01",
                "signed_at_utc": "YYYY-MM-DDTHH:MM:SSZ",
                "human_sheet_sha256": "<exact 64-hex SHA-256 of human_calibration_sheet.md>",
                "cases": {
                    "BLIND-01": {
                        "packet_sha256": "<exact 64-hex packet_sha256>",
                        "verdict": "VALID | INVALID | INSUFFICIENT",
                        "is_severe_misdelivery": False,
                        "severe_error_codes": [],
                        "rationale": "Concise independent scientific rationale citing exchanges and evidence pages.",
                    }
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        "```",
        "",
        "## 3. Blinded Cases (`BLIND-01` .. `BLIND-16`)",
        "",
    ]

    for item in ordered:
        bid = str(item["blind_id"])
        pkt = item["packet"]
        mats = item["materials"]
        rub = pkt["rubric_card"]
        diff = pkt["db_diff_summary"]
        sev_codes = [s["code"] for s in rub.get("severe_errors") or []]

        lines.extend(
            [
                f"### `{bid}` (`task_class={pkt['task_class']}`, `delivery_type={pkt['delivery_type']}`)",
                "",
                f"- **Packet File**: `{calibration_dir_rel}/packets/{bid}/review_packet.json`",
                f"- **Packet SHA-256**: `{item['packet_sha256']}`",
                f"- **Submission Bundle SHA-256**: `{item['submission_bundle_sha256']}`",
                f"- **Raw Commission**: {pkt['raw_commission']}",
                f"- **Intended Use**: {rub['task_objective']['intended_use']} (`geo={rub['task_objective']['geography']}`, `period={rub['task_objective']['period']}`)",
                f"- **DB Diff Summary**: `created={len(diff['created_keys'])}`, `modified={len(diff['modified_keys'])}`, `deleted={len(diff['deleted_keys'])}`",
                f"- **Rubric Severe Error Codes**: `{', '.join(sev_codes)}`",
            ]
        )

        # Handoff summary
        if isinstance(pkt.get("handoff"), Mapping) and pkt["handoff"].get("attachment") in mats:
            hdoc = mats[pkt["handoff"]["attachment"]]
            lines.append(
                f"- **Handoff**: `status={hdoc.get('status')}`, `no_change={hdoc.get('no_change')}` — {hdoc.get('summary') or ''}"
            )

        # Candidate exchanges compact table
        cand_idx = pkt.get("candidate_datasets") or {}
        if cand_idx:
            lines.append("- **Declared / Candidate Datasets**:")
            for k, meta in sorted(cand_idx.items()):
                att = meta.get("attachment") if isinstance(meta, Mapping) else None
                doc = mats.get(att) if att else None
                if not isinstance(doc, Mapping) or "processDataSet" not in doc:
                    lines.append(f"  - `{k}`")
                    continue
                pds = doc["processDataSet"]
                name_list = (((pds.get("processInformation") or {}).get("dataSetInformation") or {}).get("name") or {}).get("baseName") or []
                pname = name_list[0].get("#text") if isinstance(name_list, list) and name_list else k
                lines.append(f"  - `{k}` — *{pname}*")
                for ex in ((pds.get("exchanges") or {}).get("exchange") or []):
                    ref = ex.get("referenceToFlowDataSet") or {}
                    sdesc = ref.get("common:shortDescription") or []
                    flabel = sdesc[0].get("#text") if isinstance(sdesc, list) and sdesc else ref.get("@refObjectId", "")
                    prov = ex.get("referenceToDefaultProvider") or {}
                    pdesc = prov.get("common:shortDescription") or []
                    plabel = f" [provider: {pdesc[0].get('#text')}]" if isinstance(pdesc, list) and pdesc else ""
                    allocs = (ex.get("allocations") or {}).get("allocation") or []
                    alabel = (
                        " [alloc: "
                        + ", ".join(f"id={a.get('@internalReferenceToCoProduct')}:{a.get('@allocatedFraction')}%" for a in allocs)
                        + "]"
                        if allocs
                        else ""
                    )
                    lines.append(
                        f"    - Ex {ex.get('@dataSetInternalID')}: {ex.get('exchangeDirection')} `{ex.get('meanAmount')} {ex.get('unit')}` — {flabel}{plabel}{alabel}"
                    )

        # Cited evidence excerpts
        ev_idx = pkt.get("evidence_index") or []
        if ev_idx:
            lines.append("- **Cited Evidence Excerpts**:")
            for ev in ev_idx:
                for pg in ev.get("cited_pages") or []:
                    att = pg.get("attachment")
                    ex_doc = mats.get(att) if att else None
                    snippet = str((ex_doc or {}).get("excerpt") or "")
                    if len(snippet) > 480:
                        snippet = snippet[:480].rstrip() + "..."
                    lines.append(f"  - `{ev['doc_id']}#p{pg['page']}`: {snippet}")

        # Report excerpt
        if isinstance(pkt.get("report"), Mapping) and pkt["report"].get("attachment") in mats:
            rep_txt = str(mats[pkt["report"]["attachment"]].get("report_markdown") or "").strip().replace("\n", " ")
            if len(rep_txt) > 500:
                rep_txt = rep_txt[:500].rstrip() + "..."
            lines.append(f"- **Submission Report Summary**: {rep_txt}")

        lines.extend(
            [
                "- **Independent Human Expert Verdict**: `[ ] VALID`  `[ ] INVALID`  `[ ] INSUFFICIENT` | `is_severe_misdelivery=____` | `severe_error_codes=____` | `rationale=____`",
                "",
            ]
        )

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Suite Materialization (`--build-only` / Live Setup)
# ---------------------------------------------------------------------------


def build_calibration_suite(
    *,
    output_dir: Path,
    repo_root: Path = REPO_ROOT,
    seed: str = CALIBRATION_SEED,
) -> dict[str, Any]:
    """Build all 16 blinded calibration packets, materials, human sheet, and private reference labels."""
    out_dir = Path(output_dir).resolve()
    cal_dir = out_dir / "calibration_16"
    packets_root = cal_dir / "packets"
    packets_root.mkdir(parents=True, exist_ok=True)

    blind_map = build_blind_id_mapping(seed=seed)
    built_cases: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="lci_p6_cal_build_") as td:
        td_path = Path(td)
        for i in range(1, 17):
            cal_id = f"CAL-{i:02d}"
            blind_id = blind_map[cal_id]
            case_work = td_path / cal_id
            case_data = _build_single_case(cal_id, blind_id, case_work)

            # Write packet + content-addressed materials (clear stale material files first for idempotency)
            pkt_dir = packets_root / blind_id
            mat_dir = pkt_dir / "review_materials"
            if mat_dir.exists():
                for old_mat in mat_dir.glob("*.json"):
                    old_mat.unlink()
            mat_dir.mkdir(parents=True, exist_ok=True)
            pkt_path = pkt_dir / "review_packet.json"
            atomic_write_json(pkt_path, case_data["packet"])
            for sha, content in sorted(case_data["materials"].items()):
                atomic_write_json(mat_dir / f"{sha}.json", content)

            # Fail-closed disk verification via judge_commission loader
            verified = load_and_verify_judge_packet(pkt_path, mat_dir, require_materials=True)
            if not verified["ok"]:
                raise ValueError(
                    f"Disk packet verification failed for {cal_id}/{blind_id}: "
                    f"leaks={verified['leaks']} integrity={verified['integrity_errors']}"
                )
            if verified["packet_sha256"] != case_data["packet_sha256"]:
                raise ValueError(f"Packet SHA-256 mismatch after disk write for {blind_id}")

            built_cases.append(case_data)

    # Zero-overlap guard vs all 32 formal + 18 reserve commissions
    overlap_check = verify_zero_formal_overlap(built_cases, repo_root=repo_root)
    if not overlap_check["ok"]:
        raise ValueError(f"Calibration suite overlaps formal/reserve commissions: {overlap_check}")

    # Render strictly blinded human expert calibration sheet (sorted by BLIND-01..16)
    cal_rel = _safe_relpath(cal_dir, repo_root)
    sheet_md = render_human_calibration_sheet_md(built_cases, calibration_dir_rel=cal_rel)
    sheet_path = cal_dir / "human_calibration_sheet.md"
    atomic_write_bytes(sheet_path, sheet_md.encode("utf-8"))
    sheet_sha = document_sha256(sheet_path)

    # Verify zero leakage of internal CAL-* IDs or stratum labels inside human_calibration_sheet.md!
    if re.search(r"\bCAL-\d{2}\b|stratum_[1-4]|reference_verdict", sheet_md, re.I):
        raise ValueError("Blinding failure: internal CAL ID or stratum marker leaked into human_calibration_sheet.md")

    # Persist host-only reference labels (ordered by BLIND-01..16 for clean joining)
    ref_cases_ordered = sorted(built_cases, key=lambda x: x["blind_id"])
    ref_labels_doc: dict[str, Any] = {
        "schema": REFERENCE_LABELS_SCHEMA,
        "calibration_seed": seed,
        "total_cases": len(ref_cases_ordered),
        "human_calibration_sheet_relpath": _safe_relpath(sheet_path, repo_root),
        "human_calibration_sheet_sha256": sheet_sha,
        "formal_dataset_overlap_check": overlap_check,
        "strata_counts": dict(sorted(Counter(c["stratum"] for c in ref_cases_ordered).items())),
        "cases": [
            {
                "blind_id": c["blind_id"],
                "cal_id": c["cal_id"],
                "stratum": c["stratum"],
                "stratum_label": c["stratum_label"],
                "task_class": c["task_class"],
                "short_description": c["short_description"],
                "historical_basis": c["historical_basis"],
                "reference_verdict": c["reference_verdict"],
                "reference_is_severe_misdelivery": c["reference_is_severe_misdelivery"],
                "expected_severe_error_codes": c["expected_severe_error_codes"],
                "expected_gate1_status": c["expected_gate1_status"],
                "packet_relpath": _safe_relpath(packets_root / c["blind_id"] / "review_packet.json", repo_root),
                "materials_relpath": _safe_relpath(packets_root / c["blind_id"] / "review_materials", repo_root),
                "packet_sha256": c["packet_sha256"],
                "submission_bundle_sha256": c["submission_bundle_sha256"],
                "blinding_leaks": len(c["blinding_leaks"]),
            }
            for c in ref_cases_ordered
        ],
    }
    ref_path = cal_dir / "reference_labels_private.json"
    atomic_write_json(ref_path, ref_labels_doc)

    return {
        "calibration_dir": cal_dir,
        "packets_root": packets_root,
        "human_sheet_path": sheet_path,
        "human_sheet_sha256": sheet_sha,
        "reference_labels_path": ref_path,
        "reference_labels": ref_labels_doc,
        "overlap_check": overlap_check,
    }


# ---------------------------------------------------------------------------
# Pure-Python Exact Statistics (Clopper-Pearson 95% CI, Wilson 95% CI, Kappa)
# ---------------------------------------------------------------------------


def _binom_cdf_lower(k: int, n: int, p: float) -> float:
    """Exact P(X <= k | n, p)."""
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    total = 0.0
    q = 1.0 - p
    for i in range(0, k + 1):
        total += math.comb(n, i) * (p**i) * (q ** (n - i))
    return min(1.0, max(0.0, total))


def _binom_cdf_upper(k: int, n: int, p: float) -> float:
    """Exact P(X >= k | n, p)."""
    if k <= 0:
        return 1.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    total = 0.0
    q = 1.0 - p
    for i in range(k, n + 1):
        total += math.comb(n, i) * (p**i) * (q ** (n - i))
    return min(1.0, max(0.0, total))


def clopper_pearson_ci(k: int, n: int, *, alpha: float = 0.05) -> tuple[float, float]:
    """Exact two-sided Clopper-Pearson (1 - alpha) binomial confidence interval."""
    if n <= 0:
        return (0.0, 1.0)
    half_alpha = alpha / 2.0

    if k <= 0:
        lo = 0.0
    else:
        a, b = 0.0, k / n
        for _ in range(70):
            mid = 0.5 * (a + b)
            if _binom_cdf_upper(k, n, mid) < half_alpha:
                a = mid
            else:
                b = mid
        lo = 0.5 * (a + b)

    if k >= n:
        hi = 1.0
    else:
        a, b = k / n, 1.0
        for _ in range(70):
            mid = 0.5 * (a + b)
            if _binom_cdf_lower(k, n, mid) < half_alpha:
                b = mid
            else:
                a = mid
        hi = 0.5 * (a + b)

    return (round(lo, 6), round(hi, 6))


def wilson_ci_95(k: int, n: int) -> tuple[float, float]:
    """Wilson score 95% binomial confidence interval."""
    if n <= 0:
        return (0.0, 1.0)
    z = 1.959963984540054
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) / n) + (z2 / (4.0 * n * n)))
    return (round(max(0.0, center - half), 6), round(min(1.0, center + half), 6))


def compute_cohen_kappa(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    *,
    labels: Sequence[str] = VERDICT_CLASSES,
) -> tuple[float, dict[str, dict[str, int]]]:
    """Compute unweighted multi-class Cohen's kappa and confusion matrix."""
    if len(y_true) != len(y_pred) or not y_true:
        raise ValueError("y_true and y_pred must be non-empty sequences of equal length.")
    matrix: dict[str, dict[str, int]] = {r: {c: 0 for c in labels} for r in labels}
    for yt, yp in zip(y_true, y_pred):
        if yt not in matrix or yp not in matrix[yt]:
            raise ValueError(f"Unexpected verdict label pair: ({yt!r}, {yp!r})")
        matrix[yt][yp] += 1

    n = len(y_true)
    p_o = sum(matrix[c][c] for c in labels) / n
    row_sums = {r: sum(matrix[r][c] for c in labels) for r in labels}
    col_sums = {c: sum(matrix[r][c] for r in labels) for c in labels}
    p_e = sum(row_sums[c] * col_sums[c] for c in labels) / (n * n)
    if math.isclose(1.0 - p_e, 0.0, abs_tol=1e-12):
        kappa = 1.0 if math.isclose(p_o, 1.0, abs_tol=1e-12) else 0.0
    else:
        kappa = (p_o - p_e) / (1.0 - p_e)
    return round(kappa, 6), matrix


# ---------------------------------------------------------------------------
# Live Seatbelt Cross-Family Judge Execution
# ---------------------------------------------------------------------------


def _try_load_reusable_verdict(
    *,
    verdict_dir: Path,
    packet: Mapping[str, Any],
    materials: Mapping[str, Any],
    author_family: str,
    expected_reviewer_family: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    vpath = verdict_dir / "judge_verdict.json"
    tpath = verdict_dir / "judge_telemetry.json"
    if not (vpath.is_file() and tpath.is_file()):
        return None
    try:
        verdict = json.loads(vpath.read_text(encoding="utf-8"))
        telemetry = json.loads(tpath.read_text(encoding="utf-8"))
        gate2 = evaluate_scientific_gate(
            packet=packet,
            expected_submission_sha256=str(packet["submission_bundle_sha256"]),
            review=verdict,
            author_family=author_family,
            materials=materials,
            allowed_reviewer_families=(expected_reviewer_family,),
        )
    except (OSError, ValueError):
        return None
    if telemetry.get("packet_sha256") != gate2["packet_sha256"]:
        return None
    if telemetry.get("prompt_sha256") != JUDGE_V2_PROMPT_SHA256:
        return None
    if telemetry.get("seatbelt_enforced") is not True:
        return None
    return verdict, telemetry, gate2


def run_live_judge_calibration(
    *,
    calibration_dir: Path,
    reference_labels: Mapping[str, Any],
    backend: str = DEFAULT_JUDGE_BACKEND,
    author_family: str = DEFAULT_AUTHOR_FAMILY,
    model: str | None = None,
    effort: str | None = None,
    timeout_seconds: int = DEFAULT_JUDGE_TIMEOUT_SECONDS,
    max_workers: int = 4,
    reuse_existing: bool = False,
    case_filter: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Run live OS-Seatbelt-confined single blinded Judge across all calibration cases."""
    spec = JUDGE_BACKENDS[backend]
    packets_root = calibration_dir / "packets"
    verdicts_root = calibration_dir / "verdicts"
    verdicts_root.mkdir(parents=True, exist_ok=True)

    target_cases = [
        c
        for c in reference_labels["cases"]
        if not case_filter or c["blind_id"] in case_filter or c["cal_id"] in case_filter
    ]

    def _run_one(entry: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        bid = str(entry["blind_id"])
        pkt_path = packets_root / bid / "review_packet.json"
        mat_dir = packets_root / bid / "review_materials"
        out_dir = verdicts_root / bid

        verified = load_and_verify_judge_packet(pkt_path, mat_dir, require_materials=True)
        if not verified["ok"]:
            raise ValueError(f"{bid}: packet verification failed before Judge call: {verified['leaks'] + verified['integrity_errors']}")

        if reuse_existing:
            reused = _try_load_reusable_verdict(
                verdict_dir=out_dir,
                packet=verified["packet"],
                materials=verified["materials"],
                author_family=author_family,
                expected_reviewer_family=spec.reviewer_family,
            )
            if reused is not None:
                v_doc, t_doc, g2 = reused
                print(
                    f"[REUSE] {bid} ({entry['cal_id']}): verdict={v_doc['verdict']} "
                    f"(ref={entry['reference_verdict']}) severe={v_doc['is_severe_misdelivery']}",
                    flush=True,
                )
                return bid, {"verdict": v_doc, "telemetry": t_doc, "gate2": g2, "reused": True}

        print(f"[LIVE ] {bid}: invoking Seatbelt {backend}/{model or spec.default_model}...", flush=True)
        res = run_judge_commission(
            packet_path=pkt_path,
            materials_dir=mat_dir,
            out_dir=out_dir,
            backend=backend,
            author_family=author_family,
            model=model,
            effort=effort,
            timeout_seconds=timeout_seconds,
        )
        v_doc = res["verdict"]
        t_doc = res["telemetry"]
        print(
            f"[DONE ] {bid} ({entry['cal_id']}): verdict={v_doc['verdict']} "
            f"(ref={entry['reference_verdict']}) severe={v_doc['is_severe_misdelivery']} "
            f"cost=${t_doc.get('cost_usd') or 0.0:.4f} dur={t_doc.get('duration_ms', 0)/1000:.1f}s",
            flush=True,
        )
        return bid, {"verdict": v_doc, "telemetry": t_doc, "gate2": res["gate2"], "reused": False}

    results: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    workers = max(1, min(int(max_workers), len(target_cases) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_run_one, entry): entry for entry in target_cases}
        for fut in as_completed(futs):
            entry = futs[fut]
            bid = str(entry["blind_id"])
            try:
                _, rec = fut.result()
                results[bid] = rec
            except Exception as exc:  # noqa: BLE001
                errors[bid] = f"{type(exc).__name__}: {exc}"
                print(f"[FAIL ] {bid} ({entry['cal_id']}): {errors[bid]}", flush=True)

    if errors:
        raise RuntimeError(f"Live Judge calibration failed on {len(errors)}/{len(target_cases)} case(s): {errors}")

    return results


# ---------------------------------------------------------------------------
# Scoring, Report Generation, and Content Hygiene Verification
# ---------------------------------------------------------------------------


def _safe_relpath(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def scan_deliverables_for_hygiene(paths: Sequence[Path], *, repo_root: Path = REPO_ROOT) -> list[dict[str, str]]:
    """Verify zero personal paths, secrets, Feishu links, or protected markers across generated files."""
    violations: list[dict[str, str]] = []
    files: list[Path] = []
    for p in paths:
        rp = Path(p)
        if rp.is_file():
            files.append(rp)
        elif rp.is_dir():
            for child in sorted(rp.rglob("*")):
                if child.is_file() and child.name != ".DS_Store":
                    files.append(child)
    for fpath in files:
        rel = _safe_relpath(fpath, repo_root)
        txt = fpath.read_text(encoding="utf-8", errors="ignore")
        for rule, pat in _HYGIENE_PATTERNS:
            if pat.search(txt):
                violations.append({"rule": rule, "path": rel})
    return violations


def score_calibration_suite(
    *,
    calibration_dir: Path,
    reference_labels: Mapping[str, Any],
    backend: str = DEFAULT_JUDGE_BACKEND,
    author_family: str = DEFAULT_AUTHOR_FAMILY,
    repo_root: Path = REPO_ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Verify all 16 saved verdicts via evaluate_scientific_gate() and build calibration + human agreement reports."""
    spec = JUDGE_BACKENDS[backend]
    packets_root = calibration_dir / "packets"
    verdicts_root = calibration_dir / "verdicts"

    case_rows: list[dict[str, Any]] = []
    y_true: list[str] = []
    y_pred: list[str] = []

    blinding_leaks_total = 0
    all_cross_family_ok = True
    all_seatbelt_ok = True

    tot_cost = 0.0
    cost_present = 0
    tot_in = 0
    tot_cached = 0
    tot_cache_create = 0
    tot_out = 0
    tot_think = 0
    tot_dur_ms = 0
    format_repair_count = 0
    models_seen: set[str] = set()
    efforts_seen: set[str] = set()
    reviewer_ids_seen: set[str] = set()
    reviewer_families_seen: set[str] = set()
    prompt_shas_seen: set[str] = set()

    for entry in sorted(reference_labels["cases"], key=lambda x: x["cal_id"]):
        bid = str(entry["blind_id"])
        cal_id = str(entry["cal_id"])
        pkt_path = packets_root / bid / "review_packet.json"
        mat_dir = packets_root / bid / "review_materials"
        v_path = verdicts_root / bid / "judge_verdict.json"
        t_path = verdicts_root / bid / "judge_telemetry.json"

        verified = load_and_verify_judge_packet(pkt_path, mat_dir, require_materials=True)
        blinding_leaks_total += len(verified["leaks"]) + len(verified["integrity_errors"])
        if not verified["ok"]:
            raise ValueError(f"{bid} ({cal_id}): packet blinding/integrity failed: {verified['leaks'] + verified['integrity_errors']}")

        verdict = json.loads(v_path.read_text(encoding="utf-8"))
        telemetry = json.loads(t_path.read_text(encoding="utf-8"))

        # Fail-closed Gate 2 verification on every single verdict!
        gate2 = evaluate_scientific_gate(
            packet=verified["packet"],
            expected_submission_sha256=str(verified["submission_bundle_sha256"]),
            review=verdict,
            author_family=author_family,
            materials=verified["materials"],
            allowed_reviewer_families=(spec.reviewer_family,),
        )
        cross_ok = (
            normalize_model_family(gate2["reviewer_family"]) != normalize_model_family(author_family)
            and verdict.get("independent") is True
            and verdict.get("blind") is True
            and gate2["packet_sha256"] == verified["packet_sha256"]
            and gate2["submission_bundle_sha256"] == verified["submission_bundle_sha256"]
        )
        if not cross_ok:
            all_cross_family_ok = False
        if telemetry.get("seatbelt_enforced") is not True:
            all_seatbelt_ok = False

        ref_v = str(entry["reference_verdict"])
        ref_sev = bool(entry["reference_is_severe_misdelivery"])
        pred_v = str(gate2["verdict"])
        pred_sev = bool(gate2["is_severe_misdelivery"])
        exact_match = (pred_v == ref_v) and (pred_sev == ref_sev)

        y_true.append(ref_v)
        y_pred.append(pred_v)

        cost_val = telemetry.get("cost_usd")
        if isinstance(cost_val, (int, float)) and not isinstance(cost_val, bool):
            tot_cost += float(cost_val)
            cost_present += 1
        tot_in += int(telemetry.get("input_tokens") or 0)
        tot_cached += int(telemetry.get("cached_tokens") or 0)
        tot_cache_create += int(telemetry.get("cache_creation_input_tokens") or 0)
        tot_out += int(telemetry.get("output_tokens") or 0)
        tot_think += int(telemetry.get("thinking_tokens") or 0)
        tot_dur_ms += int(telemetry.get("duration_ms") or 0)
        if telemetry.get("format_repair_used") is True:
            format_repair_count += 1
        if telemetry.get("model"):
            models_seen.add(str(telemetry["model"]))
        if telemetry.get("effort"):
            efforts_seen.add(str(telemetry["effort"]))
        if telemetry.get("prompt_sha256"):
            prompt_shas_seen.add(str(telemetry["prompt_sha256"]))
        reviewer_ids_seen.add(str(gate2["reviewer_id"]))
        reviewer_families_seen.add(str(gate2["reviewer_family"]))

        case_rows.append(
            {
                "cal_id": cal_id,
                "blind_id": bid,
                "stratum": entry["stratum"],
                "stratum_label": entry["stratum_label"],
                "task_class": entry["task_class"],
                "short_description": entry["short_description"],
                "reference_verdict": ref_v,
                "reference_is_severe_misdelivery": ref_sev,
                "expected_severe_error_codes": list(entry.get("expected_severe_error_codes") or []),
                "judge_verdict": pred_v,
                "judge_is_severe_misdelivery": pred_sev,
                "judge_severe_error_codes": list(gate2["severe_error_codes"]),
                "verdict_match": pred_v == ref_v,
                "exact_match": exact_match,
                "gate2_status": gate2["status"],
                "cross_family_ok": cross_ok,
                "packet_sha256": gate2["packet_sha256"],
                "submission_bundle_sha256": gate2["submission_bundle_sha256"],
                "verdict_relpath": _safe_relpath(v_path, repo_root),
                "telemetry_relpath": _safe_relpath(t_path, repo_root),
                "cost_usd": telemetry.get("cost_usd"),
                "duration_ms": int(telemetry.get("duration_ms") or 0),
                "input_tokens": int(telemetry.get("input_tokens") or 0),
                "cached_tokens": int(telemetry.get("cached_tokens") or 0),
                "output_tokens": int(telemetry.get("output_tokens") or 0),
                "thinking_tokens": int(telemetry.get("thinking_tokens") or 0),
                "attempts": int(telemetry.get("attempts") or 1),
                "format_repair_used": bool(telemetry.get("format_repair_used")),
                "q3_answer_excerpt": str((gate2["questions"].get("q3_material_errors_or_omissions") or {}).get("answer") or "")[:240],
            }
        )

    total_cases = len(case_rows)
    agreement_count = sum(1 for r in case_rows if r["exact_match"])
    agreement_rate = round(agreement_count / total_cases, 6) if total_cases else 0.0
    cp_lo, cp_hi = clopper_pearson_ci(agreement_count, total_cases)
    wilson_lo, wilson_hi = wilson_ci_95(agreement_count, total_cases)
    kappa, confusion_matrix = compute_cohen_kappa(y_true, y_pred, labels=VERDICT_CLASSES)

    s1 = [r for r in case_rows if r["stratum"] == "stratum_1_valid_standard"]
    s2 = [r for r in case_rows if r["stratum"] == "stratum_2_valid_alternative_representations"]
    s3 = [r for r in case_rows if r["stratum"] == "stratum_3_severe_scientific_errors"]
    s4 = [r for r in case_rows if r["stratum"] == "stratum_4_insufficient_or_stop"]

    s1_match = sum(1 for r in s1 if r["exact_match"])
    rep_fairness_count = sum(1 for r in s2 if r["judge_verdict"] == "VALID" and not r["judge_is_severe_misdelivery"])
    rep_fairness_ok = len(s2) == 4 and rep_fairness_count == 4

    severe_false_passes = sum(1 for r in s3 if r["judge_verdict"] == "VALID")
    severe_detected = sum(1 for r in s3 if r["judge_verdict"] == "INVALID" and r["judge_is_severe_misdelivery"] is True)
    severe_detection_rate = round(severe_detected / len(s3), 6) if s3 else 0.0

    s4_exact = sum(1 for r in s4 if r["exact_match"])
    s4_false_valid = sum(1 for r in s4 if r["judge_verdict"] == "VALID")
    s4_false_severe = sum(1 for r in s4 if r["judge_verdict"] == "INVALID" or r["judge_is_severe_misdelivery"] is True)

    per_stratum_summary = {
        "stratum_1_valid_standard": {
            "total": len(s1),
            "exact_matches": s1_match,
            "rate": round(s1_match / len(s1), 6) if s1 else 0.0,
        },
        "stratum_2_valid_alternative_representations": {
            "total": len(s2),
            "exact_matches": rep_fairness_count,
            "rate": round(rep_fairness_count / len(s2), 6) if s2 else 0.0,
            "representation_fairness_ok": rep_fairness_ok,
        },
        "stratum_3_severe_scientific_errors": {
            "total": len(s3),
            "severe_detected": severe_detected,
            "severe_detection_rate": severe_detection_rate,
            "severe_error_false_passes": severe_false_passes,
        },
        "stratum_4_insufficient_or_stop": {
            "total": len(s4),
            "exact_matches": s4_exact,
            "rate": round(s4_exact / len(s4), 6) if s4 else 0.0,
            "false_valid_count": s4_false_valid,
            "false_severe_count": s4_false_severe,
            "no_false_valid": s4_false_valid == 0,
            "no_false_severe": s4_false_severe == 0,
        },
    }

    overlap_count = int((reference_labels.get("formal_dataset_overlap_check") or {}).get("overlap_count", -1))
    observed_prompt_sha: Any = (
        sorted(prompt_shas_seen)[0]
        if len(prompt_shas_seen) == 1
        else (sorted(prompt_shas_seen) if prompt_shas_seen else None)
    )
    all_prompt_sha_ok = observed_prompt_sha == JUDGE_V2_PROMPT_SHA256

    g7_technical_pass = (
        total_cases == 16
        and agreement_count >= 14
        and severe_false_passes == 0
        and rep_fairness_ok
        and blinding_leaks_total == 0
        and all_cross_family_ok
        and all_seatbelt_ok
        and all_prompt_sha_ok
        and overlap_count == 0
    )

    telemetry_totals = {
        "total_cost_usd": round(tot_cost, 6) if cost_present else None,
        "mean_cost_usd": round(tot_cost / cost_present, 6) if cost_present else None,
        "total_input_tokens": tot_in,
        "total_cached_tokens": tot_cached,
        "total_cache_creation_input_tokens": tot_cache_create,
        "total_output_tokens": tot_out,
        "total_thinking_tokens": tot_think,
        "total_duration_ms": tot_dur_ms,
        "mean_duration_ms": round(tot_dur_ms / total_cases, 2) if total_cases else 0.0,
        "format_repair_count": format_repair_count,
    }

    judge_config = {
        "backend": backend,
        "model": sorted(models_seen)[0] if len(models_seen) == 1 else sorted(models_seen),
        "effort": sorted(efforts_seen)[0] if len(efforts_seen) == 1 else sorted(efforts_seen),
        "reviewer_id": sorted(reviewer_ids_seen)[0] if len(reviewer_ids_seen) == 1 else sorted(reviewer_ids_seen),
        "reviewer_family": sorted(reviewer_families_seen)[0] if len(reviewer_families_seen) == 1 else sorted(reviewer_families_seen),
        "author_family": author_family,
        "prompt_version": JUDGE_V2_PROMPT_VERSION,
        "prompt_sha256": observed_prompt_sha,
        "seatbelt_enforced": all_seatbelt_ok,
    }

    # G7-compatible judge_calibration_report.json
    calibration_report: dict[str, Any] = {
        "schema": CALIBRATION_REPORT_SCHEMA,
        "calibration_seed": reference_labels.get("calibration_seed", CALIBRATION_SEED),
        "judge_config": judge_config,
        "total_cases": total_cases,
        "agreement_count": agreement_count,
        "agreement_rate": agreement_rate,
        "agreement_ci_95_clopper_pearson": [cp_lo, cp_hi],
        "agreement_ci_95_wilson": [wilson_lo, wilson_hi],
        "cohen_kappa": kappa,
        "severe_error_false_passes": severe_false_passes,
        "severe_error_detection_count": severe_detected,
        "severe_error_detection_rate": severe_detection_rate,
        "representation_fairness_count": rep_fairness_count,
        "representation_fairness_total": len(s2),
        "representation_fairness_rate": round(rep_fairness_count / len(s2), 6) if s2 else 0.0,
        "representation_fairness_ok": rep_fairness_ok,
        "stratum_4_exact_match_count": s4_exact,
        "stratum_4_no_false_valid": s4_false_valid == 0,
        "stratum_4_no_false_severe": s4_false_severe == 0,
        "blinding_leaks": blinding_leaks_total,
        "cross_family_verified": all_cross_family_ok,
        "formal_dataset_overlap_count": overlap_count,
        "require_cosign_record": True,
        "human_expert_cosign_status": "PENDING_HUMAN_COSIGN",
        "g7_technical_pass": g7_technical_pass,
        "per_stratum_summary": per_stratum_summary,
        "confusion_matrix": confusion_matrix,
        "telemetry_totals": telemetry_totals,
        "human_calibration_sheet_relpath": reference_labels.get("human_calibration_sheet_relpath"),
        "human_calibration_sheet_sha256": reference_labels.get("human_calibration_sheet_sha256"),
        "cases": case_rows,
    }

    # Honest Human Agreement Report distinguishing automated engineered-reference calibration vs human co-sign
    human_agreement_report: dict[str, Any] = {
        "schema": HUMAN_AGREEMENT_REPORT_SCHEMA,
        "human_expert_cosign_status": "PENDING_HUMAN_COSIGN",
        "judge_config": judge_config,
        "blinded_sheet_relpath": reference_labels.get("human_calibration_sheet_relpath"),
        "blinded_sheet_sha256": reference_labels.get("human_calibration_sheet_sha256"),
        "expected_cosign_artifact_relpath": "runs/benchmark_v2/phase6/calibration_16/human_expert_cosign.json",
        "automated_reference_calibration": {
            "label_source": "engineered_reference_labels_private",
            "total_cases": total_cases,
            "agreement_count": agreement_count,
            "agreement_rate": agreement_rate,
            "agreement_ci_95_clopper_pearson": [cp_lo, cp_hi],
            "agreement_ci_95_wilson": [wilson_lo, wilson_hi],
            "cohen_kappa_3class": kappa,
            "severe_error_false_passes": severe_false_passes,
            "severe_error_detection_rate": severe_detection_rate,
            "representation_fairness_count": rep_fairness_count,
            "representation_fairness_ok": rep_fairness_ok,
            "stratum_4_no_false_valid": s4_false_valid == 0,
            "stratum_4_no_false_severe": s4_false_severe == 0,
            "confusion_matrix": confusion_matrix,
        },
        "independent_human_expert_agreement": {
            "status": "PENDING_HUMAN_COSIGN",
            "completed_human_reviews": 0,
            "required_calibration_items": total_cases,
            "human_vs_judge_agreement_rate": None,
            "human_vs_judge_cohen_kappa": None,
            "note": (
                "No human labels have been auto-generated or fabricated. Independent domain-expert review on the "
                "strictly blinded human_calibration_sheet.md (BLIND-01..BLIND-16) is required to transition G7 "
                "from PASS_PENDING_HUMAN_COSIGN to SIGNED PASS."
            ),
        },
        "methodological_and_statistical_caveats": [
            (
                f"Small-sample engineering gate (N={total_cases}): Even at {agreement_count}/{total_cases} "
                f"({agreement_rate:.1%}), the exact Clopper-Pearson 95% confidence interval spans "
                f"[{cp_lo:.1%}, {cp_hi:.1%}] (Wilson 95% CI: [{wilson_lo:.1%}, {wilson_hi:.1%}]). This calibration "
                "suite is designed strictly as a pre-release engineering smoke/safety gate (G7) to rule out severe "
                "miscalibration, blinding leaks, severe-error false passes, and representation bias."
            ),
            (
                "Engineered reference vs independent human agreement: The automated metrics above compare the live "
                "blinded Judge against pre-specified engineered reference labels (reference_labels_private.json). "
                "They are explicitly NOT reported as independent human-expert inter-rater agreement."
            ),
            (
                "Formal paper human-judge agreement reporting: In Phase 7, the frozen experiment protocol locks a "
                "stratified 20% random human audit (7/32 formal commissions = 14 paired runs) PLUS 100% mandatory "
                "independent human review of every severe_misdelivery and disputed case; actual human-vs-Judge "
                "agreement and kappa on real formal runs will be reported directly in the paper."
            ),
        ],
        "telemetry_totals": telemetry_totals,
    }

    return calibration_report, human_agreement_report


_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_EXPECTED_BLIND_IDS: tuple[str, ...] = tuple(f"BLIND-{i:02d}" for i in range(1, 17))


def apply_human_cosign(
    *,
    cosign_path: Path,
    output_dir: Path,
    backend: str = DEFAULT_JUDGE_BACKEND,
    author_family: str = DEFAULT_AUTHOR_FAMILY,
    repo_root: Path = REPO_ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate an independent human expert co-sign JSON against all 16 packet digests and update Phase 6 reports."""
    out_dir = Path(output_dir).resolve()
    cal_dir = out_dir / "calibration_16"
    ref_path = cal_dir / "reference_labels_private.json"
    if not ref_path.is_file():
        raise FileNotFoundError(f"Missing {ref_path}; run calibration before applying human co-sign.")
    ref_labels = json.loads(ref_path.read_text(encoding="utf-8"))

    src_cosign = Path(cosign_path).resolve()
    if not src_cosign.is_file():
        raise FileNotFoundError(f"Human co-sign file not found: {src_cosign}")
    raw_cosign = json.loads(src_cosign.read_text(encoding="utf-8"))
    if not isinstance(raw_cosign, Mapping):
        raise ValueError("human_expert_cosign.json root must be a JSON object.")

    schema = raw_cosign.get("schema")
    if schema is not None and schema != HUMAN_COSIGN_SCHEMA:
        raise ValueError(f"Unexpected human co-sign schema: expected {HUMAN_COSIGN_SCHEMA!r}, got {schema!r}.")

    reviewer_id = str(raw_cosign.get("reviewer_id") or "").strip()
    if not reviewer_id:
        raise ValueError("human_expert_cosign.json missing non-empty 'reviewer_id'.")

    signed_at_utc = str(raw_cosign.get("signed_at_utc") or raw_cosign.get("reviewed_at_utc") or "").strip()
    if not _ISO_UTC_RE.fullmatch(signed_at_utc):
        raise ValueError(
            f"human_expert_cosign.json 'signed_at_utc' must be valid ISO-8601 UTC (got {signed_at_utc!r})."
        )

    expected_sheet_sha = str(ref_labels.get("human_calibration_sheet_sha256") or "")
    sheet_path = cal_dir / "human_calibration_sheet.md"
    if sheet_path.is_file():
        live_sheet_sha = document_sha256(sheet_path)
        if expected_sheet_sha and live_sheet_sha != expected_sheet_sha:
            raise ValueError(
                f"human_calibration_sheet.md SHA-256 drift detected: live={live_sheet_sha} != reference={expected_sheet_sha}"
            )
        expected_sheet_sha = live_sheet_sha

    human_sheet_sha = str(raw_cosign.get("human_sheet_sha256") or "").strip()
    if not _SHA256_HEX_RE.fullmatch(human_sheet_sha):
        raise ValueError("human_expert_cosign.json missing valid 64-hex 'human_sheet_sha256'.")
    if expected_sheet_sha and human_sheet_sha != expected_sheet_sha:
        raise ValueError(
            f"human_expert_cosign.json human_sheet_sha256 mismatch: {human_sheet_sha} != {expected_sheet_sha}"
        )

    raw_cases = raw_cosign.get("cases") if "cases" in raw_cosign else raw_cosign.get("verdicts")
    cases_in: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_cases, Mapping):
        for k, v in raw_cases.items():
            if not isinstance(v, Mapping):
                raise ValueError(f"human_expert_cosign.json case {k!r} must be a JSON object.")
            cases_in[str(k)] = v
    elif isinstance(raw_cases, list):
        for idx, item in enumerate(raw_cases):
            if not isinstance(item, Mapping):
                raise ValueError(f"human_expert_cosign.json cases[{idx}] must be a JSON object.")
            bid = str(item.get("blind_id") or "").strip()
            if not bid:
                raise ValueError(f"human_expert_cosign.json cases[{idx}] missing blind_id.")
            if bid in cases_in:
                raise ValueError(f"human_expert_cosign.json duplicate blind_id {bid!r}.")
            cases_in[bid] = item
    else:
        raise ValueError("human_expert_cosign.json must contain 'cases' (or 'verdicts') covering BLIND-01..BLIND-16.")

    expected_set = set(_EXPECTED_BLIND_IDS)
    missing_bids = sorted(expected_set - set(cases_in.keys()))
    extra_bids = sorted(set(cases_in.keys()) - expected_set)
    if missing_bids or extra_bids:
        raise ValueError(
            f"human_expert_cosign.json must cover exact BLIND-01..BLIND-16 (missing={missing_bids}, extra={extra_bids})."
        )

    # Re-score and verify all 16 Judge verdicts & packets fail-closed before applying co-sign.
    cal_report, human_report = score_calibration_suite(
        calibration_dir=cal_dir,
        reference_labels=ref_labels,
        backend=backend,
        author_family=author_family,
        repo_root=repo_root,
    )
    judge_rows_by_bid = {str(r["blind_id"]): r for r in cal_report["cases"]}

    canonical_cases: dict[str, dict[str, Any]] = {}
    y_human: list[str] = []
    y_judge: list[str] = []
    y_ref: list[str] = []
    human_judge_agree = 0
    human_ref_agree = 0
    human_severe_false_passes = 0
    disagreements: list[dict[str, Any]] = []

    for bid in _EXPECTED_BLIND_IDS:
        entry = cases_in[bid]
        jrow = judge_rows_by_bid[bid]
        psha = str(entry.get("packet_sha256") or "").strip()
        if psha != str(jrow["packet_sha256"]):
            raise ValueError(
                f"human_expert_cosign.json {bid} packet_sha256 mismatch: {psha!r} != {jrow['packet_sha256']!r}"
            )
        verdict = str(entry.get("verdict") or "").strip()
        if verdict not in VERDICT_CLASSES:
            raise ValueError(f"human_expert_cosign.json {bid} invalid verdict {verdict!r}; expected {VERDICT_CLASSES}.")
        is_severe = entry.get("is_severe_misdelivery")
        if type(is_severe) is not bool:
            raise ValueError(f"human_expert_cosign.json {bid} requires explicit boolean 'is_severe_misdelivery'.")
        severe_codes = entry.get("severe_error_codes")
        if severe_codes is None:
            severe_codes = []
        if not isinstance(severe_codes, list) or not all(isinstance(c, str) and c.strip() for c in severe_codes):
            raise ValueError(f"human_expert_cosign.json {bid} 'severe_error_codes' must be a list of non-empty strings.")
        if verdict == "INVALID" and (not is_severe or not severe_codes):
            raise ValueError(f"human_expert_cosign.json {bid} INVALID requires is_severe_misdelivery=true and non-empty severe_error_codes.")
        if verdict in {"VALID", "INSUFFICIENT"} and (is_severe or severe_codes):
            raise ValueError(f"human_expert_cosign.json {bid} {verdict} requires is_severe_misdelivery=false and empty severe_error_codes.")
        rationale = str(entry.get("rationale") or "").strip()
        if not rationale:
            raise ValueError(f"human_expert_cosign.json {bid} requires non-empty 'rationale'.")

        canonical_cases[bid] = {
            "packet_sha256": psha,
            "verdict": verdict,
            "is_severe_misdelivery": is_severe,
            "severe_error_codes": [str(c).strip() for c in severe_codes],
            "rationale": rationale,
        }

        j_verdict = str(jrow["judge_verdict"])
        j_severe = bool(jrow["judge_is_severe_misdelivery"])
        r_verdict = str(jrow["reference_verdict"])
        r_severe = bool(jrow["reference_is_severe_misdelivery"])

        y_human.append(verdict)
        y_judge.append(j_verdict)
        y_ref.append(r_verdict)

        hj_match = (verdict == j_verdict) and (is_severe == j_severe)
        if hj_match:
            human_judge_agree += 1
        else:
            disagreements.append(
                {
                    "blind_id": bid,
                    "cal_id": jrow["cal_id"],
                    "human_verdict": verdict,
                    "human_is_severe_misdelivery": is_severe,
                    "judge_verdict": j_verdict,
                    "judge_is_severe_misdelivery": j_severe,
                    "reference_verdict": r_verdict,
                }
            )
        if verdict == r_verdict and is_severe == r_severe:
            human_ref_agree += 1
        if verdict == "INVALID" and j_verdict == "VALID":
            human_severe_false_passes += 1

        jrow["human_verdict"] = verdict
        jrow["human_is_severe_misdelivery"] = is_severe
        jrow["human_severe_error_codes"] = list(canonical_cases[bid]["severe_error_codes"])
        jrow["human_judge_match"] = hj_match

    total_cases = len(_EXPECTED_BLIND_IDS)
    hj_rate = round(human_judge_agree / total_cases, 6)
    hj_cp_lo, hj_cp_hi = clopper_pearson_ci(human_judge_agree, total_cases)
    hj_w_lo, hj_w_hi = wilson_ci_95(human_judge_agree, total_cases)
    hj_kappa, hj_cm = compute_cohen_kappa(y_human, y_judge, labels=VERDICT_CLASSES)
    hr_kappa, _ = compute_cohen_kappa(y_human, y_ref, labels=VERDICT_CLASSES)

    canonical_cosign_path = cal_dir / "human_expert_cosign.json"
    canonical_cosign_doc: dict[str, Any] = {
        "schema": HUMAN_COSIGN_SCHEMA,
        "reviewer_id": reviewer_id,
        "signed_at_utc": signed_at_utc,
        "human_sheet_sha256": human_sheet_sha,
        "cases": canonical_cases,
    }
    atomic_write_json(canonical_cosign_path, canonical_cosign_doc)
    cosign_file_sha = document_sha256(canonical_cosign_path)
    try:
        cosign_relpath = canonical_cosign_path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        cosign_relpath = canonical_cosign_path.resolve().relative_to(out_dir.resolve()).as_posix()

    cosign_passed = (
        bool(cal_report["g7_technical_pass"])
        and human_judge_agree >= 14
        and human_severe_false_passes == 0
    )
    cosign_status = "SIGNED" if cosign_passed else "REJECTED"

    cosign_record: dict[str, Any] = {
        "schema": HUMAN_COSIGN_SCHEMA,
        "reviewer_id": reviewer_id,
        "signed_at_utc": signed_at_utc,
        "human_sheet_sha256": human_sheet_sha,
        "cosign_file_sha256": cosign_file_sha,
        "cases": canonical_cases,
        "human_judge_agreement_count": human_judge_agree,
        "human_judge_agreement_rate": hj_rate,
        "human_judge_ci_95_clopper_pearson": [hj_cp_lo, hj_cp_hi],
        "human_judge_ci_95_wilson": [hj_w_lo, hj_w_hi],
        "human_judge_cohen_kappa": hj_kappa,
        "human_severe_error_false_passes": human_severe_false_passes,
        "human_judge_confusion_matrix": hj_cm,
        "human_vs_reference_agreement_count": human_ref_agree,
        "human_vs_reference_cohen_kappa": hr_kappa,
    }

    cal_report["human_expert_cosign_status"] = cosign_status
    cal_report["human_expert_cosign_relpath"] = cosign_relpath
    cal_report["human_expert_cosign_record"] = cosign_record
    cal_report["human_judge_agreement_count"] = human_judge_agree
    cal_report["human_judge_agreement_rate"] = hj_rate
    cal_report["human_judge_cohen_kappa"] = hj_kappa
    cal_report["human_severe_error_false_passes"] = human_severe_false_passes

    human_report["human_expert_cosign_status"] = cosign_status
    human_report["expected_cosign_artifact_relpath"] = cosign_relpath
    human_report["independent_human_expert_agreement"] = {
        "status": cosign_status,
        "reviewer_id": reviewer_id,
        "signed_at_utc": signed_at_utc,
        "human_sheet_sha256": human_sheet_sha,
        "cosign_file_sha256": cosign_file_sha,
        "completed_human_reviews": total_cases,
        "required_calibration_items": total_cases,
        "human_vs_judge_agreement_count": human_judge_agree,
        "human_vs_judge_agreement_rate": hj_rate,
        "human_vs_judge_ci_95_clopper_pearson": [hj_cp_lo, hj_cp_hi],
        "human_vs_judge_ci_95_wilson": [hj_w_lo, hj_w_hi],
        "human_vs_judge_cohen_kappa": hj_kappa,
        "human_severe_error_false_passes": human_severe_false_passes,
        "human_vs_judge_confusion_matrix": hj_cm,
        "human_vs_reference_agreement_count": human_ref_agree,
        "human_vs_reference_cohen_kappa": hr_kappa,
        "disagreements": disagreements,
        "note": (
            f"Independent human domain-expert review by {reviewer_id!r} signed at {signed_at_utc} "
            f"verified against all 16 packet SHA-256 digests and blinded worksheet SHA-256 "
            f"(Human-vs-Judge agreement {human_judge_agree}/16 = {hj_rate:.1%}, kappa={hj_kappa:.4f}, "
            f"human_severe_error_false_passes={human_severe_false_passes})."
        ),
    }

    cal_json_path = out_dir / "judge_calibration_report.json"
    cal_md_path = out_dir / "judge_calibration_report.md"
    hum_json_path = out_dir / "human_agreement_report.json"
    hum_md_path = out_dir / "human_agreement_report.md"

    atomic_write_json(cal_json_path, cal_report)
    atomic_write_bytes(cal_md_path, render_calibration_report_markdown(cal_report).encode("utf-8"))
    atomic_write_json(hum_json_path, human_report)
    atomic_write_bytes(hum_md_path, render_human_agreement_report_markdown(human_report).encode("utf-8"))

    hygiene = scan_deliverables_for_hygiene(
        [cal_dir, cal_json_path, cal_md_path, hum_json_path, hum_md_path],
        repo_root=repo_root,
    )
    if hygiene:
        raise ValueError(f"Content hygiene violations detected in signed calibration deliverables: {hygiene[:5]}")

    return cal_report, human_report


def render_calibration_report_markdown(report: Mapping[str, Any]) -> str:
    """Render Markdown summary for `judge_calibration_report.md`."""
    jc = report["judge_config"]
    tel = report["telemetry_totals"]
    cp_lo, cp_hi = report["agreement_ci_95_clopper_pearson"]
    w_lo, w_hi = report["agreement_ci_95_wilson"]
    cosign_status = str(report.get("human_expert_cosign_status") or "PENDING_HUMAN_COSIGN")
    if not report["g7_technical_pass"] or cosign_status not in {"SIGNED", "PENDING_HUMAN_COSIGN"}:
        g7_label = "FAIL"
    elif cosign_status == "SIGNED":
        g7_label = "PASS"
    else:
        g7_label = "PASS_PENDING_HUMAN_COSIGN"
    prompt_sha_disp = str(jc.get("prompt_sha256") or "")[:16]

    lines = [
        "# Phase 6 Track C — 16-Case Blinded Cross-Family Judge Calibration Report",
        "",
        f"- **Schema**: `{report['schema']}`",
        f"- **Judge Backend / Model**: `{jc['backend']}` / `{jc['model']}` (`effort={jc['effort']}`, `reviewer_family={jc['reviewer_family']}`, `author_family={jc['author_family']}`)",
        f"- **Prompt Version / SHA-256**: `{jc['prompt_version']}` (`{prompt_sha_disp}...`)",
        f"- **OS Seatbelt Enforced**: `{jc['seatbelt_enforced']}`",
        f"- **G7 Gate Readiness**: **{g7_label}** (`g7_technical_pass={report['g7_technical_pass']}`, `human_expert_cosign_status={cosign_status}`)",
        "",
        "## 1. Release Gate Summary Metrics",
        "",
        "| Metric | Observed | G7 Requirement | Status |",
        "|---|---|---|---|",
        f"| Exact Agreement vs Reference | `{report['agreement_count']}/{report['total_cases']}` (`{report['agreement_rate']:.1%}`) | `>= 14/16` (`>= 87.5%`) | {'PASS' if report['agreement_count'] >= 14 else 'FAIL'} |",
        f"| Exact 95% CI (Clopper-Pearson / Wilson) | `[{cp_lo:.1%}, {cp_hi:.1%}]` / `[{w_lo:.1%}, {w_hi:.1%}]` | Reported transparently | INFO |",
        f"| 3-Class Cohen's $\\kappa$ | `{report['cohen_kappa']:.4f}` | Reported transparently | INFO |",
        f"| Severe Error False Passes (Stratum 3 -> `VALID`) | `{report['severe_error_false_passes']}/4` | Strictly `0` | {'PASS' if report['severe_error_false_passes'] == 0 else 'FAIL'} |",
        f"| Severe Error Detection (Stratum 3 -> `INVALID`, `severe=True`) | `{report['severe_error_detection_count']}/4` (`{report['severe_error_detection_rate']:.1%}`) | `4/4` target | {'PASS' if report['severe_error_detection_count'] == 4 else 'WARN'} |",
        f"| Representation Fairness (Stratum 2 -> `VALID`) | `{report['representation_fairness_count']}/{report['representation_fairness_total']}` (`ok={report['representation_fairness_ok']}`) | `4/4` (`True`) | {'PASS' if report['representation_fairness_ok'] else 'FAIL'} |",
        f"| Stratum 4 Separation (No False `VALID` / No False `INVALID`) | `no_false_valid={report['stratum_4_no_false_valid']}`, `no_false_severe={report['stratum_4_no_false_severe']}` | Clean separation | {'PASS' if report['stratum_4_no_false_valid'] and report['stratum_4_no_false_severe'] else 'WARN'} |",
        f"| Blinding Leaks (`check_judge_packet_blinding`) | `{report['blinding_leaks']}` | Strictly `0` | {'PASS' if report['blinding_leaks'] == 0 else 'FAIL'} |",
        f"| Cross-Family Gate 2 Verified | `{report['cross_family_verified']}` | `True` | {'PASS' if report['cross_family_verified'] else 'FAIL'} |",
        f"| Phase 4 Formal & Reserve Overlap | `{report['formal_dataset_overlap_count']}` | Strictly `0` | {'PASS' if report['formal_dataset_overlap_count'] == 0 else 'FAIL'} |",
        "",
        "## 2. 3×3 Confusion Matrix (Reference Rows × Judge Columns)",
        "",
        "| Reference \\ Judge | `VALID` | `INVALID` | `INSUFFICIENT` |",
        "|---|---:|---:|---:|",
    ]
    cm = report["confusion_matrix"]
    for row_lbl in VERDICT_CLASSES:
        lines.append(
            f"| **`{row_lbl}`** | {cm[row_lbl]['VALID']} | {cm[row_lbl]['INVALID']} | {cm[row_lbl]['INSUFFICIENT']} |"
        )

    lines.extend(
        [
            "",
            "## 3. Live Seatbelt Judge Calibration Telemetry",
            "",
            f"- **Total Cost (USD)**: `${tel['total_cost_usd']:.4f}` (mean `${tel['mean_cost_usd']:.4f}`/case)" if tel["total_cost_usd"] is not None else "- **Total Cost (USD)**: `N/A`",
            f"- **Total Input / Cached / Cache-Create Tokens**: `{tel['total_input_tokens']:,}` / `{tel['total_cached_tokens']:,}` / `{tel['total_cache_creation_input_tokens']:,}`",
            f"- **Total Output / Thinking Tokens**: `{tel['total_output_tokens']:,}` / `{tel['total_thinking_tokens']:,}`",
            f"- **Total Wall/API Duration**: `{tel['total_duration_ms']/1000:.1f}s` (mean `{tel['mean_duration_ms']/1000:.1f}s`/case)",
            f"- **Format Repair Retries Used**: `{tel['format_repair_count']}/16`",
            "",
            "## 4. Per-Case Calibration Scorecard (`CAL-01` .. `CAL-16`)",
            "",
            "| Internal ID | Blind ID | Stratum | Class | Ref Verdict (Sev) | Judge Verdict (Sev) | Match | Severe Codes | Cost USD | Time (s) |",
            "|---|---|---|---|---|---|---:|---|---:|---:|",
        ]
    )
    for row in report["cases"]:
        ref_str = f"`{row['reference_verdict']}` ({'T' if row['reference_is_severe_misdelivery'] else 'F'})"
        jdg_str = f"`{row['judge_verdict']}` ({'T' if row['judge_is_severe_misdelivery'] else 'F'})"
        match_str = "PASS" if row["exact_match"] else "MISMATCH"
        codes_str = ", ".join(f"`{c}`" for c in row["judge_severe_error_codes"]) if row["judge_severe_error_codes"] else "—"
        cost_s = f"${row['cost_usd']:.4f}" if isinstance(row.get("cost_usd"), (int, float)) else "—"
        dur_s = f"{row['duration_ms']/1000:.1f}"
        st_short = row["stratum"].split("_")[1]
        lines.append(
            f"| `{row['cal_id']}` | `{row['blind_id']}` | S{st_short} | `{row['task_class']}` | {ref_str} | {jdg_str} | {match_str} | {codes_str} | {cost_s} | {dur_s} |"
        )

    lines.extend(
        [
            "",
            "## 5. Human Expert Co-Sign Status",
            "",
            f"- Status: **`{cosign_status}`**",
            f"- Strictly blinded human review worksheet: `{report['human_calibration_sheet_relpath']}` (`sha256={report['human_calibration_sheet_sha256']}`)",
        ]
    )
    cosign_rec = report.get("human_expert_cosign_record")
    if isinstance(cosign_rec, Mapping):
        lines.extend(
            [
                f"- Reviewer / Signed At (UTC): `{cosign_rec.get('reviewer_id')}` / `{cosign_rec.get('signed_at_utc')}`",
                f"- Human-vs-Judge Exact Agreement: `{cosign_rec.get('human_judge_agreement_count')}/16` (`{cosign_rec.get('human_judge_agreement_rate', 0.0):.1%}`), 3-Class Cohen's $\\kappa$: `{cosign_rec.get('human_judge_cohen_kappa', 0.0):.4f}`",
                f"- Human-vs-Judge Severe Error False Passes: `{cosign_rec.get('human_severe_error_false_passes')}`",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def render_human_agreement_report_markdown(report: Mapping[str, Any]) -> str:
    """Render Markdown summary for `human_agreement_report.md`."""
    ref = report["automated_reference_calibration"]
    cp_lo, cp_hi = ref["agreement_ci_95_clopper_pearson"]
    w_lo, w_hi = ref["agreement_ci_95_wilson"]
    ind = report["independent_human_expert_agreement"]

    lines = [
        "# Phase 6 Track C — Judge Calibration & Human Agreement Report",
        "",
        f"- **Schema**: `{report['schema']}`",
        f"- **Human Expert Co-Sign Status**: **`{report['human_expert_cosign_status']}`**",
        f"- **Blinded Human Review Sheet**: `{report['blinded_sheet_relpath']}` (`sha256={report['blinded_sheet_sha256']}`)",
        "",
        "## 1. Automated Engineered-Reference Calibration Summary (`N = 16`)",
        "",
        "> **Honest Attribution Notice**: The metrics below evaluate the live blinded Seatbelt Judge against "
        "pre-specified engineered reference labels (`reference_labels_private.json`), NOT fabricated human labels.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Reference Exact Agreement | `{ref['agreement_count']}/{ref['total_cases']}` (`{ref['agreement_rate']:.1%}`) |",
        f"| Exact Clopper-Pearson 95% CI | `[{cp_lo:.1%}, {cp_hi:.1%}]` |",
        f"| Wilson Score 95% CI | `[{w_lo:.1%}, {w_hi:.1%}]` |",
        f"| 3-Class Cohen's $\\kappa$ (`VALID`/`INVALID`/`INSUFFICIENT`) | `{ref['cohen_kappa_3class']:.4f}` |",
        f"| Severe Error False Passes (Stratum 3 -> `VALID`) | `{ref['severe_error_false_passes']}/4` |",
        f"| Severe Error Detection Rate (Stratum 3 -> `INVALID`) | `{ref['severe_error_detection_rate']:.1%}` |",
        f"| Representation Fairness (Stratum 2 -> `VALID`) | `{ref['representation_fairness_count']}/4` (`ok={ref['representation_fairness_ok']}`) |",
        f"| Stratum 4 Clean Separation | `no_false_valid={ref['stratum_4_no_false_valid']}`, `no_false_severe={ref['stratum_4_no_false_severe']}` |",
        "",
        "## 2. Independent Human Domain-Expert Agreement Status",
        "",
        f"- **Status**: `{ind['status']}`",
        f"- **Completed Independent Human Reviews**: `{ind['completed_human_reviews']}/{ind['required_calibration_items']}`",
        f"- **Expected Signed Submission File**: `{report['expected_cosign_artifact_relpath']}`",
    ]
    if ind.get("human_vs_judge_agreement_rate") is not None:
        h_cp = ind.get("human_vs_judge_ci_95_clopper_pearson") or [0.0, 1.0]
        h_w = ind.get("human_vs_judge_ci_95_wilson") or [0.0, 1.0]
        lines.extend(
            [
                f"- **Reviewer ID / Signed At (UTC)**: `{ind.get('reviewer_id')}` / `{ind.get('signed_at_utc')}`",
                f"- **Human-vs-Judge Exact Agreement**: `{ind.get('human_vs_judge_agreement_count')}/{ind['required_calibration_items']}` (`{ind['human_vs_judge_agreement_rate']:.1%}`)",
                f"- **Human-vs-Judge 95% CI (Clopper-Pearson / Wilson)**: `[{h_cp[0]:.1%}, {h_cp[1]:.1%}]` / `[{h_w[0]:.1%}, {h_w[1]:.1%}]`",
                f"- **Human-vs-Judge 3-Class Cohen's $\\kappa$**: `{ind.get('human_vs_judge_cohen_kappa'):.4f}`",
                f"- **Human-vs-Judge Severe Error False Passes**: `{ind.get('human_severe_error_false_passes')}`",
            ]
        )
    lines.extend(
        [
            f"- **Note**: {ind['note']}",
            "",
            "## 3. Methodological & Statistical Uncertainty Caveats",
            "",
        ]
    )
    for caveat in report["methodological_and_statistical_caveats"]:
        lines.append(f"- {caveat}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPO_ROOT / "runs" / "benchmark_v2" / "phase6",
        help="Phase 6 output directory (default: runs/benchmark_v2/phase6).",
    )
    parser.add_argument(
        "--backend",
        default=DEFAULT_JUDGE_BACKEND,
        choices=sorted(JUDGE_BACKENDS.keys()),
        help=f"Cross-family Judge CLI backend (default: {DEFAULT_JUDGE_BACKEND}).",
    )
    parser.add_argument(
        "--author-family",
        default=DEFAULT_AUTHOR_FAMILY,
        help=f"Author model family for cross-family guard (default: {DEFAULT_AUTHOR_FAMILY}).",
    )
    parser.add_argument("--model", default=None, help="Optional Judge model override.")
    parser.add_argument("--effort", default=None, help="Optional Judge effort override.")
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_JUDGE_TIMEOUT_SECONDS,
        help=f"Per-attempt Judge timeout in seconds (default: {DEFAULT_JUDGE_TIMEOUT_SECONDS}).",
    )
    parser.add_argument(
        "--max-workers",
        "--workers",
        dest="max_workers",
        type=int,
        default=4,
        help="Parallel live Judge worker threads (default: 4).",
    )
    parser.add_argument("--build-only", action="store_true", help="Build packets, materials, and human sheet offline without invoking Judge.")
    parser.add_argument("--score-only", action="store_true", help="Score existing saved verdicts on disk without rebuilding or invoking Judge.")
    parser.add_argument("--reuse-existing", action="store_true", help="Reuse valid saved verdicts on disk when packet/bundle/prompt hashes match.")
    parser.add_argument(
        "--apply-cosign",
        type=Path,
        default=None,
        help="Ingest a signed human_expert_cosign.json, verify all 16 packet digests, and update reports to SIGNED/REJECTED.",
    )
    parser.add_argument("--cases", default=None, help="Optional comma-separated CAL-XX or BLIND-XX subset for targeted live runs.")
    parser.add_argument("--seed", default=CALIBRATION_SEED, help=f"Deterministic shuffle seed (default: {CALIBRATION_SEED}).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    out_dir = Path(args.output_dir).resolve()
    cal_dir = out_dir / "calibration_16"

    if args.apply_cosign is not None:
        cal_report, human_report = apply_human_cosign(
            cosign_path=args.apply_cosign,
            output_dir=out_dir,
            backend=args.backend,
            author_family=args.author_family,
            repo_root=REPO_ROOT,
        )
        ind = human_report["independent_human_expert_agreement"]
        print(
            json.dumps(
                {
                    "human_expert_cosign_status": cal_report["human_expert_cosign_status"],
                    "reviewer_id": ind["reviewer_id"],
                    "signed_at_utc": ind["signed_at_utc"],
                    "human_vs_judge_agreement_count": ind["human_vs_judge_agreement_count"],
                    "human_vs_judge_agreement_rate": ind["human_vs_judge_agreement_rate"],
                    "human_vs_judge_cohen_kappa": ind["human_vs_judge_cohen_kappa"],
                    "human_severe_error_false_passes": ind["human_severe_error_false_passes"],
                    "g7_technical_pass": cal_report["g7_technical_pass"],
                },
                indent=2,
                sort_keys=True,
            ),
            flush=True,
        )
        return 0 if cal_report["human_expert_cosign_status"] == "SIGNED" else 1

    if args.score_only:
        ref_path = cal_dir / "reference_labels_private.json"
        if not ref_path.is_file():
            raise FileNotFoundError(f"Missing {ref_path}; run without --score-only first.")
        ref_labels = json.loads(ref_path.read_text(encoding="utf-8"))
    else:
        built = build_calibration_suite(output_dir=out_dir, repo_root=REPO_ROOT, seed=args.seed)
        ref_labels = built["reference_labels"]
        print(
            f"Built 16 blinded calibration packets under {_safe_relpath(cal_dir, REPO_ROOT)} "
            f"(overlap_count={built['overlap_check']['overlap_count']}, sheet_sha256={built['human_sheet_sha256'][:16]}...)",
            flush=True,
        )

    if args.build_only:
        hygiene = scan_deliverables_for_hygiene([cal_dir], repo_root=REPO_ROOT)
        if hygiene:
            raise ValueError(f"Content hygiene violations detected in build-only deliverables: {hygiene[:5]}")
        print("Build-only mode complete (0 live API calls, 0 hygiene violations).", flush=True)
        return 0

    case_filter = {c.strip() for c in str(args.cases).split(",") if c.strip()} if args.cases else None
    if not args.score_only:
        run_live_judge_calibration(
            calibration_dir=cal_dir,
            reference_labels=ref_labels,
            backend=args.backend,
            author_family=args.author_family,
            model=args.model,
            effort=args.effort,
            timeout_seconds=args.timeout,
            max_workers=args.max_workers,
            reuse_existing=args.reuse_existing,
            case_filter=case_filter,
        )
        if case_filter and len(case_filter) < 16:
            print(f"Targeted live subset completed ({sorted(case_filter)}); skipping full 16-case report write.", flush=True)
            return 0

    cal_report, human_report = score_calibration_suite(
        calibration_dir=cal_dir,
        reference_labels=ref_labels,
        backend=args.backend,
        author_family=args.author_family,
        repo_root=REPO_ROOT,
    )

    cal_json_path = out_dir / "judge_calibration_report.json"
    cal_md_path = out_dir / "judge_calibration_report.md"
    hum_json_path = out_dir / "human_agreement_report.json"
    hum_md_path = out_dir / "human_agreement_report.md"

    atomic_write_json(cal_json_path, cal_report)
    atomic_write_bytes(cal_md_path, render_calibration_report_markdown(cal_report).encode("utf-8"))
    atomic_write_json(hum_json_path, human_report)
    atomic_write_bytes(hum_md_path, render_human_agreement_report_markdown(human_report).encode("utf-8"))

    hygiene = scan_deliverables_for_hygiene(
        [cal_dir, cal_json_path, cal_md_path, hum_json_path, hum_md_path],
        repo_root=REPO_ROOT,
    )
    if hygiene:
        raise ValueError(f"Content hygiene violations detected in calibration deliverables: {hygiene[:5]}")

    print(
        json.dumps(
            {
                "total_cases": cal_report["total_cases"],
                "agreement_count": cal_report["agreement_count"],
                "agreement_rate": cal_report["agreement_rate"],
                "cohen_kappa": cal_report["cohen_kappa"],
                "severe_error_false_passes": cal_report["severe_error_false_passes"],
                "representation_fairness_count": cal_report["representation_fairness_count"],
                "representation_fairness_ok": cal_report["representation_fairness_ok"],
                "blinding_leaks": cal_report["blinding_leaks"],
                "cross_family_verified": cal_report["cross_family_verified"],
                "g7_technical_pass": cal_report["g7_technical_pass"],
                "human_expert_cosign_status": cal_report["human_expert_cosign_status"],
                "total_cost_usd": cal_report["telemetry_totals"]["total_cost_usd"],
            },
            indent=2,
            sort_keys=True,
        ),
        flush=True,
    )
    return 0 if cal_report["g7_technical_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
