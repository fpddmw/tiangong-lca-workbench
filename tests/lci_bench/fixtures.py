"""Clean synthetic native-TIDAS and corpus fixtures for lci_bench unit tests."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import sys
from typing import Any

_EXP_DIR = str(Path(__file__).resolve().parents[2])
if _EXP_DIR not in sys.path:
    sys.path.insert(0, _EXP_DIR)

from lci_bench.schemas import atomic_write_json, sha256_file
from lci_bench.store import CorpusStore, TidasStore

def seal_fixture_database(stage: Path) -> None:
    """Simulate the execution boundary for a controlled temporary DB in a test."""
    if not stage.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise ValueError("Only seal temporary test fixtures")
    path = stage / ".bench_control/state_lineage.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["result_state_sha256"] is None
    state["result_state_sha256"] = sha256_file(stage / "workspace/db/lci_store.sqlite")
    atomic_write_json(path, state)


UG_MASS_UUID = "00000000-0000-4000-8000-000000000101"
FP_MASS_UUID = "00000000-0000-4000-8000-000000000102"
FLOW_PROD_UUID = "00000000-0000-4000-8000-000000000201"
FLOW_COMP_UUID = "00000000-0000-4000-8000-000000000202"
FLOW_EMIT_UUID = "00000000-0000-4000-8000-000000000203"
PROC_BASE_UUID = "00000000-0000-4000-8000-000000000301"
PROC_COMP_UUID = "00000000-0000-4000-8000-000000000302"
VER = "01.01.000"


def _lang(en: str, zh: str) -> list[dict[str, str]]:
    return [{"@xml:lang": "en", "#text": en}, {"@xml:lang": "zh", "#text": zh}]


def make_unit_group_mass(uuid_val: str = UG_MASS_UUID, version: str = VER) -> dict[str, Any]:
    return {
        "unitGroupDataSet": {
            "unitGroupInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "common:name": _lang("Units of mass", "质量单位组"),
                },
                "quantitativeReference": {"referenceToReferenceUnit": "0"},
            },
            "units": {
                "unit": [
                    {"@dataSetInternalID": "0", "name": "kg", "meanValue": "1"},
                    {"@dataSetInternalID": "1", "name": "t", "meanValue": "1000"},
                ]
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-07T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def make_flow_property_mass(
    uuid_val: str = FP_MASS_UUID,
    ug_uuid: str = UG_MASS_UUID,
    version: str = VER,
) -> dict[str, Any]:
    return {
        "flowPropertyDataSet": {
            "flowPropertiesInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "common:name": _lang("Mass", "质量"),
                },
                "quantitativeReference": {
                    "referenceToReferenceUnitGroup": {
                        "@type": "unit group data set",
                        "@refObjectId": ug_uuid,
                        "@version": version,
                    }
                },
            },
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-07T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def make_flow(
    uuid_val: str,
    en_name: str,
    zh_name: str,
    *,
    flow_type: str = "Product flow",
    fp_uuid: str = FP_MASS_UUID,
    version: str = VER,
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
                            "@version": version,
                            "common:shortDescription": _lang("Mass", "质量"),
                        },
                        "meanValue": "1",
                    }
                ]
            },
            "modellingAndValidation": {"LCIMethod": {"typeOfDataSet": flow_type}},
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-07T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def make_process(
    uuid_val: str,
    en_name: str,
    zh_name: str,
    exchanges: list[dict[str, Any]],
    *,
    qref_id: str = "0",
    location: str = "CN",
    version: str = VER,
    comment_en: str = "Derived from primary engineering mass balance table.",
    comment_zh: str = "依据原始工程物料平衡表推导。",
) -> dict[str, Any]:
    return {
        "processDataSet": {
            "processInformation": {
                "dataSetInformation": {
                    "common:UUID": uuid_val,
                    "name": {"baseName": _lang(en_name, zh_name)},
                    "common:generalComment": _lang(comment_en, comment_zh),
                },
                "quantitativeReference": {"referenceToReferenceFlow": qref_id},
                "geography": {"locationOfOperationSupplyOrProduction": {"@location": location}},
            },
            "exchanges": {"exchange": exchanges},
            "administrativeInformation": {
                "dataEntryBy": {"common:timeStamp": "2026-12-07T00:00:00Z"},
                "publicationAndOwnership": {"common:dataSetVersion": version},
            },
        }
    }


def seed_base_db_and_corpus(root: Path, *, cow: bool = False) -> tuple[Path, Path]:
    db_dir = root / "base_db"
    corpus_dir = root / "base_corpus"
    if cow:
        import sqlite3
        from contextlib import closing

        from sandbox_store.materialize_base import initialize_store_schema

        db_dir.mkdir(parents=True)
        with closing(sqlite3.connect(db_dir / "lci_store.sqlite")) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            initialize_store_schema(conn)
    store = TidasStore(db_dir)
    store.put_dataset(make_unit_group_mass())
    store.put_dataset(make_flow_property_mass())
    store.put_dataset(make_flow(FLOW_PROD_UUID, "Waterglass binder", "水玻璃粘结剂"))
    store.put_dataset(
        make_flow(
            FLOW_EMIT_UUID,
            "Carbon dioxide, fossil",
            "二氧化碳，化石",
            flow_type="Elementary flow",
            elem_category="Emissions to air",
        )
    )
    base_proc = make_process(
        PROC_BASE_UUID,
        "Waterglass binder production",
        "水玻璃粘结剂生产",
        [
            {
                "@dataSetInternalID": "0",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": FLOW_PROD_UUID,
                    "@version": VER,
                },
                "exchangeDirection": "Output",
                "meanAmount": "1.0",
                "unit": "kg",
            },
            {
                "@dataSetInternalID": "1",
                "referenceToFlowDataSet": {
                    "@type": "flow data set",
                    "@refObjectId": FLOW_EMIT_UUID,
                    "@version": VER,
                },
                "exchangeDirection": "Output",
                "meanAmount": "0.15",
                "unit": "kg",
            },
        ],
    )
    # Include platform fields to verify materialization strips them cleanly
    base_proc["owner"] = "legacy_user_1"
    base_proc["stateCode"] = 100
    store.put_dataset(base_proc)

    docs_dir = corpus_dir / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / "DOC-001.md").write_text(
        "[Page 1]\n# Overview\nPolycarboxylate admixture production report.\n\n"
        "[Page 2]\n## Table 1 Material Balance\n"
        "| Material | Amount | Unit |\n|---|---|---|\n"
        "| PCE monomer | 1.0 | kg |\n| Waterglass binder | 0.5 | kg |\n",
        encoding="utf-8",
    )
    (docs_dir / "DOC-FUTURE.md").write_text(
        "[Page 1]\n# Future Stage 2\nExpanded concrete mix table.\n",
        encoding="utf-8",
    )
    atomic_write_json(
        corpus_dir / "catalog.json",
        {
            "documents": [
                {"doc_id": "DOC-001", "title": "PCE Admixture Report", "sector": "chemicals", "doc_genre": "eia_report"},
                {"doc_id": "DOC-FUTURE", "title": "Concrete Expansion Report", "sector": "building", "doc_genre": "eia_report"},
            ]
        },
    )
    CorpusStore(corpus_dir).rebuild_index()
    return db_dir, corpus_dir
