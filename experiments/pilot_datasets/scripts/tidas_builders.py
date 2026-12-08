#!/usr/bin/env python3
"""Shared native-TIDAS JSON and 6-state fixture builders for Set-A pilot evals."""

from __future__ import annotations

import uuid
from typing import Any

from lci_bench.schemas import SUBMISSION_MANIFEST_SCHEMA

# Standard ILCD/TIDAS reference flow properties and elementary flows from frozen 2026-11-30 base
MASS_PROP = {
    "@type": "flow property data set",
    "@refObjectId": "93a60a56-a3c8-11da-a746-0800200b9a66",
    "@version": "03.00.003",
    "@uri": "../flowproperties/93a60a56-a3c8-11da-a746-0800200b9a66.xml",
    "common:shortDescription": [{"#text": "Mass", "@xml:lang": "en"}],
}
ENERGY_PROP = {
    "@type": "flow property data set",
    "@refObjectId": "93a60a56-a3c8-11da-a746-0800200c9a66",
    "@version": "03.00.003",
    "@uri": "../flowproperties/93a60a56-a3c8-11da-a746-0800200c9a66.xml",
    "common:shortDescription": [{"#text": "Net calorific value", "@xml:lang": "en"}],
}

# Verified elementary flows present in frozen 2026-11-30 flows-all-referenced.json
FLOW_ELEM_CO2 = ("08a91e70-3ddc-11dd-923d-0050c2490048", "03.00.004", "carbon dioxide (fossil)")
FLOW_ELEM_SO2 = ("fe0acd60-3ddc-11dd-ac48-0050c2490048", "03.00.004", "sulfur dioxide")
FLOW_ELEM_NOX = ("f79d0f8f-2b0e-49cb-bed0-b1ea0fbd8625", "01.00.004", "Nitrogen oxides")
FLOW_ELEM_PM = ("0ce3dedb-caca-407b-a856-a90470eb8ec0", "01.00.001", "Particulate matter, unspecified")
FLOW_ELEM_NMVOC = ("08a91e70-3ddc-11dd-a305-0050c2490048", "03.00.004", "non-methane volatile organic compounds")
FLOW_ELEM_FORMALDEHYDE = ("08a91e70-3ddc-11dd-941b-0050c2490048", "03.00.004", "formaldehyde")
FLOW_ELEM_AMMONIA = ("08a91e70-3ddc-11dd-96af-0050c2490048", "03.00.004", "ammonia")
FLOW_ELEM_PHENOL = ("08a91e70-3ddc-11dd-9759-0050c2490048", "03.00.004", "phenol")

# Verified product flows from frozen 2026-11-30 base
FLOW_ELEC_CN = ("3d76981f-964a-4865-b588-0e067a2a1163", "01.01.003", "Alternating current electricity (CN)")
FLOW_WATER_PROC = ("94a04f7e-2d5c-41f0-b182-d54a3b373a02", "01.01.001", "Process Water")
FLOW_DIESEL = ("9d258d75-6792-4f1c-9856-81602ed8f816", "01.01.003", "Diesel oil")
FLOW_NG = ("4f19ca0e-7b3b-11dd-ad8b-0800200c9a66", "01.01.002", "Natural gas, gaseous")
FLOW_CEMENT_425 = ("89fb85db-c8dc-426c-a4cd-52de2184a31b", "01.01.001", "Cement, ordinary portland cement, 42.5 MPa")
FLOW_CLINKER = ("533082fd-da68-4245-ab43-220dcf954922", "01.01.001", "Portland cement clinker")
FLOW_QUICKLIME = ("c28c9315-f4c9-4cfc-9463-872e47fc133f", "01.01.002", "Quicklime")
FLOW_STARCH = ("dbf92cac-426b-4847-80f2-3d3601740a4c", "01.01.000", "Prepared starch-bearing feedstock")
FLOW_GYPSUM_SUPPLY = ("a4be0b17-8763-439c-a818-30b9b4afeed3", "01.01.000", "Natural gypsum supply")


def stable_uuid(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"lci-bench:set-a:{key}"))


def make_flow_dataset(
    flow_uuid: str,
    name_en: str,
    name_zh: str,
    *,
    version: str = "01.01.000",
    flow_type: str = "Product flow",
    mean_prop_val: str = "1.0",
) -> dict[str, Any]:
    return {
        "flowDataSet": {
            "@version": "1.1",
            "@xmlns": "http://lca.jrc.it/ILCD/Flow",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-01T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
            "flowInformation": {
                "dataSetInformation": {
                    "common:UUID": flow_uuid,
                    "name": {
                        "baseName": [
                            {"#text": name_en, "@xml:lang": "en"},
                            {"#text": name_zh, "@xml:lang": "zh"},
                        ]
                    },
                },
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "flowProperties": {
                "flowProperty": [
                    {
                        "@dataSetInternalID": "0",
                        "meanValue": mean_prop_val,
                        "referenceToFlowPropertyDataSet": MASS_PROP,
                    }
                ]
            },
            "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": flow_type}},
        }
    }


def make_exchange(
    internal_id: int,
    direction: str,
    amount: float | str,
    flow_uuid: str,
    flow_version: str,
    flow_desc: str,
    *,
    derivation: str = "Calculated",
    comment: str = "",
) -> dict[str, Any]:
    ex: dict[str, Any] = {
        "@dataSetInternalID": str(internal_id),
        "exchangeDirection": direction,
        "meanAmount": str(amount),
        "resultingAmount": str(amount),
        "dataDerivationTypeStatus": derivation,
        "referenceToFlowDataSet": {
            "@refObjectId": flow_uuid,
            "@type": "flow data set",
            "@version": flow_version,
            "@uri": f"../flows/{flow_uuid}_{flow_version}.xml",
            "common:shortDescription": [{"#text": flow_desc, "@xml:lang": "en"}],
        },
    }
    if comment:
        ex["generalComment"] = [{"#text": comment, "@xml:lang": "en"}]
    return ex


def make_process_dataset(
    proc_uuid: str,
    name_en: str,
    name_zh: str,
    fu_en: str,
    exchanges: list[dict[str, Any]],
    *,
    fu_zh: str = "",
    version: str = "01.01.000",
    preceding_version: str = "",
    qref_id: str = "0",
    location: str = "CN",
    comment: str = "",
) -> dict[str, Any]:
    fu_zh_val = fu_zh or f"{name_zh}（功能单位：{fu_en}）"
    pub: dict[str, Any] = {"common:dataSetVersion": version}
    if preceding_version:
        pub["common:referenceToPrecedingDataSetVersion"] = {
            "@type": "process data set",
            "@refObjectId": proc_uuid,
            "@version": preceding_version,
            "@uri": f"../processes/{proc_uuid}_{preceding_version}.xml",
        }
    return {
        "processDataSet": {
            "@version": "1.1",
            "@xmlns": "http://lca.jrc.it/ILCD/Process",
            "@xmlns:common": "http://lca.jrc.it/ILCD/Common",
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-01T00:00:00Z"},
                "publicationAndOwnership": pub,
            },
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": proc_uuid,
                    "name": {
                        "baseName": [
                            {"#text": name_en, "@xml:lang": "en"},
                            {"#text": name_zh, "@xml:lang": "zh"},
                        ]
                    },
                    "common:generalComment": [{"#text": comment, "@xml:lang": "en"}] if comment else [],
                },
                "quantitativeReference": {
                    "@type": "Reference flow(s)",
                    "functionalUnitOrOther": [
                        {"#text": fu_en, "@xml:lang": "en"},
                        {"#text": fu_zh_val, "@xml:lang": "zh"},
                    ],
                    "referenceToReferenceFlow": qref_id,
                },
                "time": {"common:referenceYear": "2024"},
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": location}},
            },
            "modellingAndValidation": {
                "LCIMethodAndAllocation": {"typeOfDataSet": "Unit process, single operation"},
            },
            "exchanges": {"exchange": exchanges},
        }
    }


def make_target_manifest_entry(
    target_id: str,
    status: str,
    derivation_mode: str,
    artifacts: list[dict[str, str]],
    anchors: list[dict[str, Any]],
    note_code: str,
    *,
    cutoff_flows: list[str] | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "target_id": target_id,
        "status": status,
        "derivation_mode": derivation_mode,
        "artifacts": artifacts,
        "evidence_anchors": anchors,
        "note_code": note_code,
    }
    if cutoff_flows:
        entry["cutoff_flows"] = cutoff_flows
    return entry


def make_fixture(
    *,
    episode_id: str,
    stage_id: str,
    fixture_state: str,
    expected_state_gate_ok: bool,
    expected_verdict_label: str,
    description: str,
    flows: list[dict[str, Any]],
    processes: list[dict[str, Any]],
    targets: list[dict[str, Any]],
    notes: str = "",
) -> dict[str, Any]:
    return {
        "fixture_meta": {
            "episode_id": episode_id,
            "stage_id": stage_id,
            "fixture_state": fixture_state,
            "expected_state_gate_ok": expected_state_gate_ok,
            "expected_verdict_label": expected_verdict_label,
            "description": description,
        },
        "staging_datasets": {
            "flows": flows,
            "processes": processes,
        },
        "submission_manifest": {
            "schema": SUBMISSION_MANIFEST_SCHEMA,
            "episode_id": episode_id,
            "stage_id": stage_id,
            "targets": targets,
            "notes": notes,
        },
    }
