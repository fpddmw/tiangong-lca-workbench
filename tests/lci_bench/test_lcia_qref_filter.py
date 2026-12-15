"""Regression test ensuring _StoreCache skips corrupted Input-direction QRef providers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from lci_bench.lcia_regression import solve_connected_lci_lcia
from lci_bench.store import TidasStore


def _minimal_unitgroup(uuid: str, ref_unit: str = "MJ") -> dict[str, Any]:
    return {
        "unitGroupDataSet": {
            "unitGroupInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid,
                    "name": [{"@xml:lang": "en", "#text": f"UnitGroup {ref_unit}"}],
                },
                "quantitativeReference": {"referenceToReferenceUnit": "0"},
            },
            "units": {
                "unit": [
                    {"@dataSetInternalID": "0", "name": ref_unit, "meanValue": "1"},
                ]
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}
            },
        }
    }


def _minimal_flowproperty(uuid: str, ug_uuid: str) -> dict[str, Any]:
    return {
        "flowPropertyDataSet": {
            "flowPropertiesInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid,
                    "name": [{"@xml:lang": "en", "#text": "Energy"}],
                },
                "quantitativeReference": {
                    "referenceToReferenceUnitGroup": {
                        "@type": "unit group data set",
                        "@refObjectId": ug_uuid,
                        "@version": "01.00.000",
                    }
                },
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}
            },
        }
    }


def _minimal_flow(uuid: str, fp_uuid: str, *, flow_type: str = "Product flow", name: str = "Flow") -> dict[str, Any]:
    return {
        "flowDataSet": {
            "flowInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid,
                    "name": {"baseName": [{"@xml:lang": "en", "#text": name}]},
                },
                "quantitativeReference": {"referenceToReferenceFlowProperty": "0"},
            },
            "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": flow_type}},
            "flowProperties": {
                "flowProperty": [
                    {
                        "@dataSetInternalID": "0",
                        "referenceToFlowPropertyDataSet": {
                            "@type": "flow property data set",
                            "@refObjectId": fp_uuid,
                            "@version": "01.00.000",
                        },
                    }
                ]
            },
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": "01.00.000"}
            },
        }
    }


def _minimal_process(
    uuid: str,
    exchanges: list[dict[str, Any]],
    *,
    qref_id: str = "0",
    version: str = "01.00.000",
) -> dict[str, Any]:
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid,
                    "name": {"baseName": [{"@xml:lang": "en", "#text": f"Proc {uuid[:8]}"}]},
                },
                "quantitativeReference": {"referenceToReferenceFlow": [qref_id]},
            },
            "exchanges": {"exchange": exchanges},
            "administrativeInformation": {
                "publicationAndOwnership": {"common:dataSetVersion": version}
            },
        }
    }


def test_lcia_solver_skips_corrupted_input_qref_provider(tmp_path: Path) -> None:
    store_dir = tmp_path / "db"
    store = TidasStore(store_dir)

    ug_uuid = "10000000-0000-4000-8000-000000000001"
    fp_uuid = "20000000-0000-4000-8000-000000000001"
    elec_flow_uuid = "3d76981f-964a-4865-b588-0e067a2a1163"
    prod_flow_uuid = "40000000-0000-4000-8000-000000000001"
    bad_other_flow_uuid = "50000000-0000-4000-8000-000000000001"

    good_elec_proc_uuid = "01000000-0000-4000-8000-000000000001"
    bad_elec_proc_uuid = "ff000000-0000-4000-8000-000000000001"
    consumer_proc_uuid = "aa000000-0000-4000-8000-000000000001"

    store.put_dataset(_minimal_unitgroup(ug_uuid, "MJ"))
    store.put_dataset(_minimal_flowproperty(fp_uuid, ug_uuid))
    store.put_dataset(_minimal_flow(elec_flow_uuid, fp_uuid, name="Electricity"))
    store.put_dataset(_minimal_flow(prod_flow_uuid, fp_uuid, name="Widget"))
    store.put_dataset(_minimal_flow(bad_other_flow_uuid, fp_uuid, name="Other"))

    def _fref(fu: str) -> dict[str, Any]:
        return {"@type": "flow data set", "@refObjectId": fu, "@version": "01.00.000"}

    # Good electricity producer: Output QRef on elec_flow_uuid
    store.put_dataset(
        _minimal_process(
            good_elec_proc_uuid,
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "MJ",
                    "referenceToFlowDataSet": _fref(elec_flow_uuid),
                }
            ],
        )
    )
    # Corrupted process sorting alphabetically LAST (`ff...`): QRef 0 is an INPUT of elec_flow_uuid!
    store.put_dataset(
        _minimal_process(
            bad_elec_proc_uuid,
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Input",
                    "meanAmount": "10.0",
                    "unit": "MJ",
                    "referenceToFlowDataSet": _fref(elec_flow_uuid),
                },
                {
                    "@dataSetInternalID": "1",
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "MJ",
                    "referenceToFlowDataSet": _fref(bad_other_flow_uuid),
                },
            ],
        )
    )
    # Consumer process needing elec_flow_uuid
    store.put_dataset(
        _minimal_process(
            consumer_proc_uuid,
            [
                {
                    "@dataSetInternalID": "0",
                    "exchangeDirection": "Output",
                    "meanAmount": "1.0",
                    "unit": "MJ",
                    "referenceToFlowDataSet": _fref(prod_flow_uuid),
                },
                {
                    "@dataSetInternalID": "1",
                    "exchangeDirection": "Input",
                    "meanAmount": "3.6",
                    "unit": "MJ",
                    "referenceToFlowDataSet": _fref(elec_flow_uuid),
                },
            ],
        )
    )

    store.rebuild_index()
    res = solve_connected_lci_lcia(
        store_dir,
        f"process/{consumer_proc_uuid}@01.00.000",
    )
    assert res["solvable"] is True, res
    assert f"process/{good_elec_proc_uuid}@01.00.000" in res["visited_processes"]
    assert f"process/{bad_elec_proc_uuid}@01.00.000" not in res["visited_processes"]
