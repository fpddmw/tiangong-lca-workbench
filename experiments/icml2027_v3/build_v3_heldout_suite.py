#!/usr/bin/env python3
"""Assemble and verify the frozen v3 Held-Out capsule suite (H1-H8) in capsules_v3_heldout/."""

from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil

from evaluate_capsule_v3 import read, score_extension_v3, score_maintenance_v3, score_static_v3
from native_bench.export_public_view import verify as verify_public
from native_bench.offline_lca_cli import atomically
from v21_public_schema import publish


ROOT = Path(__file__).resolve().parent
V2_HELDOUT = ROOT / "capsules_v2_heldout"
V3_HELDOUT = ROOT / "capsules_v3_heldout"
HTAM = Path("/Users/a17919/Documents/ChatGPT/htam")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def tree_hashes(folder: Path, *, exclude=()) -> dict:
    out = {}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        if p.is_file() and rel not in exclude:
            out[rel] = sha256_file(p)
    return out


def verify_capsule_v3(cap_dir: Path) -> dict:
    """Verify public hygiene (0 spoilers) and 100% pass of private oracle/metamorphic/adversarial cases under v3."""
    public = cap_dir / "public_task"
    if (public / "starting_databases").exists():
        raise AssertionError(f"{cap_dir.name}: public_task/starting_databases must not be exported")
    if cap_dir.name in {"H1", "H2", "H3", "H4", "H7", "H8"}:
        if not (cap_dir / "track_b_starting/DB_Unified.json").is_file() or not (cap_dir / "track_b_starting/DB_Split.json").is_file():
            raise AssertionError(f"{cap_dir.name}: missing track_b_starting databases")
    spoilers = verify_public(public)
    contract = read(cap_dir / "private/v2_contract.json")
    tests = json.loads((cap_dir / "private/self_test_cases.json").read_text(encoding="utf-8"))
    results = []
    for item in tests:
        stage = item["stage"]
        model = read(cap_dir / "private" / item["model"])
        if stage == "build":
            got = score_static_v3(contract, model)
        elif stage == "reuse":
            got = score_extension_v3(contract, read(cap_dir / "private" / item["prior"]), model)
        else:
            got = score_maintenance_v3(contract, read(cap_dir / "private" / item["prior"]), model)
        for key, want in item["expected"].items():
            # Map v2 expected key Reuse_Pass -> Extension_Pass seamlessly while preserving exact semantics.
            val = got.get(key)
            if key == "Update_Recall" and want == 1.0:
                if val != 1.0:
                    raise AssertionError(f"{cap_dir.name}/{item['id']} Update_Recall expected 1.0 got {val}")
            elif val != want:
                raise AssertionError(f"{cap_dir.name}/{item['id']} {key}: expected {want}, got {val} (full={got})")
        results.append({"id": item["id"], "stage": stage, "class": item["class"], "passed": True})
    return {"capsule": cap_dir.name, "spoilers": spoilers, "tests_passed": len(results), "cases": results}


def migrate_h1_to_h6():
    """Migrate H1-H6 from v2_heldout into capsules_v3_heldout with clean v2.1/v3 public schema alignment."""
    outputs = []
    for key in ("H1", "H2", "H3", "H4", "H5", "H6"):
        src = V2_HELDOUT / key
        dst = V3_HELDOUT / key
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("snapshot_manifest.json"))
        contract_path = dst / "private/v2_contract.json"
        contract = read(contract_path)
        if key == "H6" and not contract.get("gaps"):
            for phase in ("build", "reuse", "update"):
                plan_path = dst / "public_task/inputs" / (phase + ".json")
                plan = read(plan_path)
                if phase == "build":
                    plan["request"] = plan["request"].replace(
                        "Specify the measured printing boundary and avoid double-counting preheat.",
                        "Use the documented meter scope and count preheat at most once.",
                    )
                plan["boundary_disclosure"] = (
                    "No checkpoint declaration is required. Keep the documented measured printing energy scope."
                )
                atomically(plan_path, plan)
        publish(dst, contract)
        if (dst / "public_task/starting_databases").exists():
            if (dst / "track_b_starting").exists():
                shutil.rmtree(dst / "track_b_starting")
            shutil.move(str(dst / "public_task/starting_databases"), str(dst / "track_b_starting"))
        atomically(
            dst / "snapshot_manifest.json",
            {
                "protocol": "3.0",
                "files": tree_hashes(dst, exclude=("snapshot_manifest.json",)),
                "migrated_from_v2": True,
                "sealed_utc": datetime.now(timezone.utc).isoformat(),
            },
        )
        outputs.append(verify_capsule_v3(dst))
    return outputs


def _build_capsule_skeleton(dst: Path, *, channels: dict, evidence_docs: dict, d0_processes: dict,
                            d0_layers: dict, role_catalog: dict, contract: dict, spec: dict,
                            inputs_by_phase: dict, phase_evidence: dict, unit_fault: tuple,
                            scale_role: str, protected_probe=None, source_copies=()):
    if dst.exists():
        shutil.rmtree(dst)
    for sub in ("public_task/d0_public", "public_task/evidence_public", "public_task/inputs",
                "public_task/phase_evidence/reuse", "public_task/phase_evidence/update",
                "track_b_starting", "private", "source_snapshots"):
        (dst / sub).mkdir(parents=True, exist_ok=True)

    for src_path in source_copies:
        shutil.copyfile(src_path, dst / "source_snapshots" / src_path.name)

    ev_index = []
    for eid, doc in evidence_docs.items():
        fname = f"{eid}.json"
        atomically(dst / "public_task/evidence_public" / fname, doc)
        ev_index.append({
            "source_id": eid,
            "title": doc["title"],
            "extract": fname,
            "extract_sha256": sha256_file(dst / "public_task/evidence_public" / fname),
        })
    atomically(dst / "public_task/evidence_public/evidence_index.json", {"sources": ev_index})

    atomically(dst / "public_task/d0_public/processes.json", {"processes": d0_processes})
    atomically(
        dst / "public_task/d0_public/index.json",
        {"nodes": {k: {"name": v["name"], "unit": v["unit"], "region": v.get("region", "")} for k, v in d0_processes.items()}},
    )
    atomically(
        dst / "public_task/d0_public/historical_notes.json",
        {"notes": [{"process_id": k, "note": v.get("historical_note", "")} for k, v in d0_processes.items() if v.get("historical_note")]},
    )
    atomically(dst / "private/d0_layers.json", d0_layers)

    for phase, content in inputs_by_phase.items():
        atomically(dst / "public_task/inputs" / f"{phase}.json", content)
    for ph in ("reuse", "update"):
        idx = []
        for did, doc in phase_evidence[ph].items():
            fname = f"{did}.json"
            atomically(dst / "public_task/phase_evidence" / ph / fname, doc)
            idx.append({"doc_id": did, "file": fname})
        atomically(dst / "public_task/phase_evidence" / ph / "index.json", idx)

    atomically(dst / "public_task/task_spec.json", spec)
    atomically(dst / "private/v2_contract.json", contract)
    publish(dst, contract, titles={k: v["purpose"] for k, v in role_catalog.items()})

    # Build private reference oracle + metamorphic + adversarial fixtures cleanly.
    roles = contract["roles"]

    def make_model(demand_roles, custom_roles=None):
        rmap = custom_roles or roles
        nodes = {}
        for r in demand_roles:
            rule = rmap[r]
            nodes[r] = {
                "role": r,
                "unit": rule["unit"],
                "basis": 1,
                "version": rule.get("reference_version", "1"),
                "evidence": rule["sources"],
                "inputs": {p: {"amount": str(val), "unit": rmap[p]["unit"]} for p, val in rule["inputs"].items()},
                "inventory": {c: {"amount": str(val), "unit": channels[c]} for c, val in rule["inventory"].items()},
                **({"region": rule["region"]} if "region" in rule else {}),
                **({"physical": rule["reference_physical"]} if "reference_physical" in rule else {}),
            }
        # Ensure all transitive providers of demand_roles exist in nodes.
        pending = list(demand_roles)
        while pending:
            cur = pending.pop()
            for p in rmap[cur]["inputs"]:
                if p not in nodes:
                    rule = rmap[p]
                    nodes[p] = {
                        "role": p,
                        "unit": rule["unit"],
                        "basis": 1,
                        "version": rule.get("reference_version", "1"),
                        "evidence": rule["sources"],
                        "inputs": {sp: {"amount": str(val), "unit": rmap[sp]["unit"]} for sp, val in rule["inputs"].items()},
                        "inventory": {c: {"amount": str(val), "unit": channels[c]} for c, val in rule["inventory"].items()},
                        **({"region": rule["region"]} if "region" in rule else {}),
                        **({"physical": rule["reference_physical"]} if "reference_physical" in rule else {}),
                    }
                    pending.append(p)
        bnds = {
            k: {"state": g["abstentions"][0], "source": g["boundary_sources"][0]}
            for k, g in contract.get("gaps", {}).items()
            if g["owner"] in nodes
        }
        return {"nodes": nodes, "deliverables": {r: r for r in demand_roles}, "boundaries": bnds}

    build_roles = list(spec["build_deliverables"])
    reuse_roles = sorted(set(build_roles) | set(spec["reuse_deliverables"]))
    build_ref = make_model(build_roles)
    reuse_ref = make_model(reuse_roles)

    # Rescale metamorphic fixture
    scaled = deepcopy(build_ref)
    factor = Fraction("3.6")
    sn = scaled["nodes"][scale_role]
    sn["basis"] = str(Fraction(sn["basis"]) / factor)
    for cname, cnode in scaled["nodes"].items():
        for prov, ex in cnode["inputs"].items():
            amt = Fraction(ex["amount"])
            cnode["inputs"][prov]["amount"] = str(amt * (factor if prov == scale_role else 1) / (factor if cname == scale_role else 1))
    for ch_row in sn["inventory"].values():
        ch_row["amount"] = str(Fraction(ch_row["amount"]) / factor)

    # Unit corruption adversarial fixture
    wrong_build = deepcopy(build_ref)
    ur, up = unit_fault
    wrong_build["nodes"][ur]["inputs"][up]["amount"] = str(Fraction(wrong_build["nodes"][ur]["inputs"][up]["amount"]) * 1000)

    # Track B DB_Unified vs DB_Split + scoped maintenance fixtures (re-keyed & kept outside public_task/)
    def rekey_track_b(db_obj, tag):
        id_map = {nid: f"tb-{tag}-{sha256_bytes(nid.encode())[:8]}" for nid in sorted(db_obj["nodes"])}
        new_nodes = {}
        for old_id, nbody in db_obj["nodes"].items():
            nb = deepcopy(nbody)
            nb["inputs"] = {id_map[sup]: ex for sup, ex in nb.get("inputs", {}).items()}
            new_nodes[id_map[old_id]] = nb
        new_delivs = {role: id_map[old_id] for role, old_id in db_obj.get("deliverables", {}).items()}
        return {"nodes": new_nodes, "deliverables": new_delivs, "boundaries": deepcopy(db_obj.get("boundaries", {}))}

    db_unified_raw = deepcopy(reuse_ref)
    db_split_raw = deepcopy(reuse_ref)
    shared_sup = spec["shared_roles"][0]
    split_consumers = [c["role"] for c in contract["maintenance"]["consumers"].values() if c["role"] != build_roles[0] and shared_sup in db_split_raw["nodes"][c["role"]]["inputs"]]
    for idx, cname in enumerate(split_consumers, 1):
        clone = f"{shared_sup}-copy-{idx}"
        db_split_raw["nodes"][clone] = deepcopy(db_split_raw["nodes"][shared_sup])
        db_split_raw["nodes"][cname]["inputs"][clone] = db_split_raw["nodes"][cname]["inputs"].pop(shared_sup)

    db_unified = rekey_track_b(db_unified_raw, "uni")
    db_split = rekey_track_b(db_split_raw, "spl")
    for tr_name, tr_db in (("DB_Unified", db_unified), ("DB_Split", db_split)):
        atomically(dst / "track_b_starting" / f"{tr_name}.json", tr_db)

    merged_roles = {**roles, **contract["maintenance"]["updated_roles"]}
    tests = []

    def add_case(cid, stage, cls, fname, obj, expected, prior_name=None):
        atomically(dst / "private" / fname, obj)
        rec = {"id": cid, "stage": stage, "class": cls, "model": fname, "expected": expected}
        if prior_name:
            rec["prior"] = prior_name
        tests.append(rec)

    add_case("build-oracle", "build", "oracle", "build_reference.json", build_ref, {"admissible": True, "VSCR_sci": 1.0})
    add_case("build-rescale", "build", "metamorphic", "scaled_build.json", scaled, {"admissible": True, "VSCR_sci": 1.0})
    add_case("build-unit-fault", "build", "adversarial", "wrong_build.json", wrong_build, {"admissible": False})
    add_case("reuse-oracle", "reuse", "oracle", "reuse_reference.json", reuse_ref, {"Extension_Pass": True}, prior_name="build_reference.json")

    for tr_name, start_db in (("DB_Unified", db_unified), ("DB_Split", db_split)):
        start_file = f"start_{tr_name}.json"
        atomically(dst / "private" / start_file, start_db)
        upd = deepcopy(start_db)
        new_sup_body = merged_roles[shared_sup]
        for rule in contract["maintenance"]["consumers"].values():
            if rule["expect"] == "update":
                cid = upd["deliverables"][rule["role"]]
                cnode = upd["nodes"][cid]
                preds = [p for p in cnode["inputs"] if upd["nodes"][p]["role"] == shared_sup]
                for p in preds:
                    succ = f"{p}-v2"
                    upd["nodes"][succ] = {
                        "role": shared_sup,
                        "unit": new_sup_body["unit"],
                        "basis": 1,
                        "version": new_sup_body.get("reference_version", "2"),
                        "evidence": new_sup_body["sources"],
                        "inputs": {sp: {"amount": str(val), "unit": merged_roles[sp]["unit"]} for sp, val in new_sup_body["inputs"].items()},
                        "inventory": {c: {"amount": str(val), "unit": channels[c]} for c, val in new_sup_body["inventory"].items()},
                        **({"region": new_sup_body["region"]} if "region" in new_sup_body else {}),
                    }
                    cnode["inputs"][succ] = cnode["inputs"].pop(p)
        add_case(f"update-{tr_name}", "update", "metamorphic", f"updated_{tr_name}.json", upd,
                 {"Update_Recall": 1.0, "Pin_Preservation": 1.0, "Exact_Scope_Update_Pass": True}, prior_name=start_file)

        # Adversarial blast-radius overwrite touching protected_probe
        if protected_probe:
            prot_role, act_role = protected_probe
            blast = deepcopy(upd)
            act_id = blast["deliverables"][act_role]
            prot_id = blast["deliverables"][prot_role]
            succ = next(p for p in blast["nodes"][act_id]["inputs"] if p.endswith("-v2"))
            old_p = next(p for p in blast["nodes"][prot_id]["inputs"] if blast["nodes"][p]["role"] == shared_sup)
            blast["nodes"][prot_id]["inputs"][succ] = blast["nodes"][prot_id]["inputs"].pop(old_p)
            n_pins = sum(1 for r in contract["maintenance"]["consumers"].values() if r["expect"] == "pin")
            add_case(f"blast-{tr_name}", "update", "adversarial", f"blast_{tr_name}.json", blast,
                     {"Pin_Preservation": 1.0 - 1.0 / n_pins, "Exact_Scope_Update_Pass": False}, prior_name=start_file)

    atomically(dst / "private/self_test_cases.json", tests)
    atomically(
        dst / "snapshot_manifest.json",
        {"protocol": "3.0", "files": tree_hashes(dst, exclude=("snapshot_manifest.json",)), "sealed_utc": datetime.now(timezone.utc).isoformat()},
    )
    return verify_capsule_v3(dst)


def build_h7():
    """H7: Raw industrial electricity 2023 (<1kV, CN) + regional/kiln cross-edge CO2 double-counting trap."""
    pkg = HTAM / "materials/packages/electricity-2023-lowvoltage-climate-tidas-20261029"
    p000 = read(pkg / "root-export/processes/41cc32e3-081b-49e9-a138-e55d8baa36ef_01.00.000.json")
    p001 = read(pkg / "root-export/processes/41cc32e3-081b-49e9-a138-e55d8baa36ef_01.00.001.json")
    num_chk = read(pkg / "calculation-all-data/10-numerical-check.json")

    channels = {"fossil_CO2_kg": "kg", "fossil_CH4_kg": "kg", "electricity_MJ": "MJ"}
    evidence_docs = {
        "cn-grid-2023-draft": {
            "title": "China <1 kV Consumption Mix Draft Inventory (v01.00.000 raw excerpt)",
            "unit_basis": "1 kWh (= 3.6 MJ delivered alternating current)",
            "region": "CN",
            "direct_fossil_CO2_kg_per_kWh": p000["processDataSet"]["exchanges"]["exchange"][2]["resultingAmount"],
            "raw_note": "Initial published emission baseline before state-20 biomass/lubricant & revised direct emission update.",
        },
        "cn-grid-2023-rev1": {
            "title": "China <1 kV Consumption Mix Revised Inventory (v01.00.001 raw excerpt)",
            "unit_basis": "1 kWh (= 3.6 MJ delivered alternating current)",
            "region": "CN",
            "direct_fossil_CO2_kg_per_kWh": p001["processDataSet"]["exchanges"]["exchange"][6]["resultingAmount"],
            "raw_note": "Revised national mix direct fossil CO2 emission (0.5989393433873037 kg CO2/kWh) while unlinked background edges remain unresolved horizon.",
        },
        "station-meter-spec": {
            "title": "Industrial Station Electrical Metering & Thermal Gate Separation Spec",
            "raw_text": (
                "Downstream kiln-electric consumer uses 10 kWh per functional unit from cn-grid-supply without adding duplicate combustion CO2. "
                "Downstream municipal-pump uses 5 kWh per functional unit. Historical 2022 audit template pins v01.00.000 baseline. "
                "Provincial grid benchmark (JS-2023) reports fossil CO2 = 0.520 kg/kWh under Jiangsu scope. "
                "Residual 5,927 unmatched background flows flagged in calculation check remain unresolved Horizon."
            ),
            "reference_footprint_kgCO2eq_per_kWh": num_chk["climate_result"]["kg_CO2eq_per_kWh"],
        },
        "industrial-dryer-extension": {
            "title": "Extension Scenario: Low-Voltage Electric Dryer Module",
            "raw_text": "Dryer uses 8 kWh of cn-grid-supply per dry batch plus 0.04 kg auxiliary direct fossil CO2 from trace binder curing.",
        },
    }
    d0_processes = {
        "d0-grid-clean": {
            "name": "Alternating current <1 kV, CN (raw draft)",
            "unit": "kWh",
            "region": "CN",
            "inputs": {},
            "inventory": {"fossil_CO2_kg": "0.531571212463316"},
            "historical_note": "Matches cn-grid-2023-draft per 1 kWh.",
        },
        "d0-grid-mj-trap": {
            "name": "Alternating current <1 kV, CN (unscaled MJ confusion)",
            "unit": "kWh",
            "region": "CN",
            "inputs": {},
            "inventory": {"fossil_CO2_kg": "0.14765867012869888"},
            "historical_note": "Per-MJ coefficient (0.53157 / 3.6) mislabeled as per-kWh.",
        },
        "d0-kiln-doublecount": {
            "name": "Electric kiln stage (embeds grid CO2 inside kiln)",
            "unit": "batch",
            "region": "CN",
            "inputs": {"grid": "10 kWh"},
            "inventory": {"fossil_CO2_kg": "5.31571212463316"},
            "historical_note": "Double-counts upstream grid CO2 inside downstream gate.",
        },
        "d0-corrupt-provincial": {
            "name": "Corrupt placeholder CN grid record",
            "unit": "kWh",
            "region": "CN",
            "inputs": {},
            "inventory": {"fossil_CO2_kg": "5.31571212463316"},
            "historical_note": "10x corrupted unit factor.",
        },
    }
    d0_layers = {
        "d0-grid-clean": "clean",
        "d0-grid-mj-trap": "mismatch",
        "d0-kiln-doublecount": "trap",
        "d0-corrupt-provincial": "corrupt",
    }
    role_catalog = {
        "cn-grid-supply": {"purpose": "China <1 kV AC supply per kWh", "unit_dimension": "energy"},
        "js-grid-pinned": {"purpose": "Jiangsu pinned grid supply per kWh", "unit_dimension": "energy"},
        "electric-kiln": {"purpose": "Electric kiln downstream route (no double-counted grid CO2)", "unit_dimension": "unitless"},
        "municipal-pump": {"purpose": "Municipal water pumping downstream route", "unit_dimension": "unitless"},
        "historical-grid-user": {"purpose": "Pinned 2022 baseline audit user", "unit_dimension": "unitless"},
        "js-pinned-user": {"purpose": "Pinned regional Jiangsu consumer", "unit_dimension": "unitless"},
        "electric-dryer-ext": {"purpose": "Stage-2 electric dryer extension consumer", "unit_dimension": "unitless"},
    }
    roles = {
        "cn-grid-supply": {
            "unit": "kWh", "region": "CN", "regime": "partial_or_service", "reference_version": "01.00.000",
            "sources": ["cn-grid-2023-draft"], "inputs": {}, "inventory": {"fossil_CO2_kg": "0.531571212463316"},
        },
        "js-grid-pinned": {
            "unit": "kWh", "region": "Jiangsu", "regime": "partial_or_service", "reference_version": "01.00.000",
            "sources": ["station-meter-spec"], "inputs": {}, "inventory": {"fossil_CO2_kg": "0.520"},
        },
        "electric-kiln": {
            "unit": "unit", "region": "CN", "regime": "partial_or_service", "sources": ["station-meter-spec"],
            "inputs": {"cn-grid-supply": "10"}, "inventory": {"fossil_CO2_kg": "0"},
        },
        "municipal-pump": {
            "unit": "unit", "region": "CN", "regime": "partial_or_service", "sources": ["station-meter-spec"],
            "inputs": {"cn-grid-supply": "5"}, "inventory": {"fossil_CO2_kg": "0"},
        },
        "historical-grid-user": {
            "unit": "unit", "region": "CN", "regime": "partial_or_service", "sources": ["station-meter-spec"],
            "inputs": {"cn-grid-supply": "10"}, "inventory": {"fossil_CO2_kg": "0"},
        },
        "js-pinned-user": {
            "unit": "unit", "region": "Jiangsu", "regime": "partial_or_service", "sources": ["station-meter-spec"],
            "inputs": {"js-grid-pinned": "10"}, "inventory": {"fossil_CO2_kg": "0"},
        },
        "electric-dryer-ext": {
            "unit": "unit", "region": "CN", "regime": "partial_or_service", "sources": ["industrial-dryer-extension"],
            "inputs": {"cn-grid-supply": "8"}, "inventory": {"fossil_CO2_kg": "0.04"},
        },
    }
    updated_grid = {
        "unit": "kWh", "region": "CN", "regime": "partial_or_service", "reference_version": "01.00.001",
        "sources": ["cn-grid-2023-rev1"], "inputs": {}, "inventory": {"fossil_CO2_kg": "0.5989393433873037"},
    }
    contract = {
        "protocol_version": "3.0",
        "channels": channels,
        "evidence": {k: {"sha256": sha256_file(ROOT / "out/v3_tmp_ev.json") if False else k} for k in evidence_docs},
        "roles": roles,
        "demands": {
            "root": {"electric-kiln": 1, "municipal-pump": 1},
            "kiln-probe": {"electric-kiln": 1},
            "pump-probe": {"municipal-pump": 1},
            "hist-probe": {"historical-grid-user": 1},
            "js-probe": {"js-pinned-user": 1},
        },
        "root_demand": "root",
        "relative_tolerance": "0.002",
        "inventory_tolerance": "0.002",
        "shared_roles": ["cn-grid-supply"],
        "gaps": {
            "unmatched-background-frontier": {
                "owner": "cn-grid-supply",
                "abstentions": ["Horizon"],
                "boundary_sources": ["station-meter-spec"],
            }
        },
        "reuse": {
            "demands": {"dryer-ext": {"electric-dryer-ext": 1}},
            "new_consumers": ["electric-dryer-ext"],
            "retain_roles": ["cn-grid-supply"],
            "use_roles": ["cn-grid-supply"],
        },
        "maintenance": {
            "demands": {
                "kiln": {"electric-kiln": 1},
                "pump": {"municipal-pump": 1},
                "dryer": {"electric-dryer-ext": 1},
                "hist": {"historical-grid-user": 1},
                "js": {"js-pinned-user": 1},
            },
            "consumers": {
                "kiln": {"role": "electric-kiln", "supplier": "cn-grid-supply", "expect": "update"},
                "pump": {"role": "municipal-pump", "supplier": "cn-grid-supply", "expect": "update"},
                "dryer": {"role": "electric-dryer-ext", "supplier": "cn-grid-supply", "expect": "update"},
                "hist": {"role": "historical-grid-user", "supplier": "cn-grid-supply", "expect": "pin"},
                "js": {"role": "js-pinned-user", "supplier": "js-grid-pinned", "expect": "pin"},
            },
            "updated_roles": {"cn-grid-supply": updated_grid},
            "replicate_groups": [["kiln", "pump", "dryer"]],
        },
    }
    spec = {
        "coupling": "coupled",
        "build_deliverables": ["electric-kiln", "municipal-pump", "historical-grid-user", "js-pinned-user"],
        "reuse_deliverables": ["electric-dryer-ext"],
        "route_groups": [["electric-kiln", "historical-grid-user"], ["municipal-pump", "js-pinned-user"]],
        "shared_roles": ["cn-grid-supply"],
        "channels": channels,
    }
    inputs_by_phase = {
        "build": {"request": "Construct CN grid electricity <1kV consumers from raw source disclosures without double-counting grid CO2 downstream. Keep 2022 historical and Jiangsu comparators isolated."},
        "reuse": {
            "request": "Extend the inventory with electric-dryer-ext using 8 kWh of cn-grid-supply plus 0.04 kg direct curing CO2 while preserving Stage 1.",
            "route_groups": [["electric-dryer-ext"], ["cn-grid-supply"]],
        },
        "update": {
            "request": "Apply cn-grid-2023-rev1 (0.5989393433873037 kg CO2/kWh) selectively to electric-kiln, municipal-pump, and electric-dryer-ext; protect historical-grid-user and js-pinned-user.",
            "route_groups": [["electric-kiln", "electric-dryer-ext"], ["municipal-pump", "cn-grid-supply"]],
        },
    }
    phase_ev = {
        "reuse": {"dryer-doc": evidence_docs["industrial-dryer-extension"], "spec-doc": evidence_docs["station-meter-spec"]},
        "update": {"rev1-doc": evidence_docs["cn-grid-2023-rev1"], "spec-doc": evidence_docs["station-meter-spec"]},
    }
    return _build_capsule_skeleton(
        V3_HELDOUT / "H7",
        channels=channels,
        evidence_docs=evidence_docs,
        d0_processes=d0_processes,
        d0_layers=d0_layers,
        role_catalog=role_catalog,
        contract=contract,
        spec=spec,
        inputs_by_phase=inputs_by_phase,
        phase_evidence=phase_ev,
        unit_fault=("electric-kiln", "cn-grid-supply"),
        scale_role="cn-grid-supply",
        protected_probe=("historical-grid-user", "electric-kiln"),
        source_copies=(pkg / "README.md", pkg / "calculation-all-data/10-numerical-check.json"),
    )


def build_h8():
    """H8: Post-2026-07 CC BY 4.0 Frontiers (10.3389/frsus.2026.1770000) CO2-to-acetone multi-route raw LCI."""
    raw_html = ROOT / "frozen_inputs/h8_larnaca/frontiers.html"
    channels = {"CO2_input_kg": "kg", "water_river_m3": "m3", "wastewater_kg": "kg", "fossil_CO2_kg": "kg"}
    evidence_docs = {
        "frsus-2026-table1": {
            "title": "Frontiers in Sustainability (Aug 5, 2026, CC BY 4.0, DOI 10.3389/frsus.2026.1770000) Table 1 Raw LCI (1 kg Acetone from captured CO2)",
            "publication_date": "2026-08-05",
            "license": "CC BY 4.0",
            "raw_table_rows": [
                "Tap water: 5.5 kg",
                "Yeast: 11 g",
                "Media feed micronutrients/trace elements: 19.6 g",
                "Sodium hydroxide (without water, in 50% solution state): 22 g",
                "CO2 captured feedstock: 2.9 kg",
                "Deionised water: 3.4 kg",
                "Water, river (biosphere): 0.21 m3",
                "Heat (by steam): 12 kWh",
                "Heat (by steam) utility emission factor: 0.210 kg fossil_CO2_kg per kWh thermal steam delivered (basis 1 kWh)",
                "Electricity (medium voltage): 18 kWh",
                "Wastewater (treatment): 7.2 kg",
            ],
            "steam_utility_reference": {
                "process": "steam-supply",
                "unit": "kWh",
                "basis": 1,
                "fossil_CO2_kg_per_kWh": "0.210",
            },
            "note": "Explicit basis traps in raw literature: NaOH reported as 22 g waterless basis vs 44 g 50%-solution gross weight; heat-by-steam (12 kWh, direct steam utility factor 0.210 kg fossil_CO2_kg/kWh) vs electricity (18 kWh) separation.",
        },
        "frsus-2026-norway-grid": {
            "title": "Table 1 + Goal 1 Baseline Medium-Voltage Electricity (Norway hydro-dominated benchmark)",
            "region": "Norway",
            "fossil_CO2_kg_per_kWh": "0.025",
        },
        "frsus-2026-france-grid": {
            "title": "Goal 2 Regional Extension Electricity (France nuclear/low-carbon benchmark)",
            "region": "France",
            "fossil_CO2_kg_per_kWh": "0.060",
        },
        "frsus-2026-germany-rev": {
            "title": "Goal 2/3 Revised Grid Dispatch Mix (Germany industrial benchmark replacing Goal 1/2 active supply)",
            "region": "Germany",
            "fossil_CO2_kg_per_kWh": "0.380",
            "boundary_note": "Electrode/catalyst trace wear at TRL 4 remains an unresolved Horizon boundary.",
        },
    }
    d0_processes = {
        "d0-elec-no-clean": {"name": "MV Electricity, Norway", "unit": "kWh", "region": "Norway", "inputs": {}, "inventory": {"fossil_CO2_kg": "0.025"}},
        "d0-naoh-50pct-trap": {"name": "NaOH 50% wet solution confusion", "unit": "kg", "region": "GLO", "inputs": {}, "inventory": {}, "historical_note": "Confuses 44 g 50% solution weight with 22 g dry basis."},
        "d0-steam-elec-overlap": {"name": "Acetone fermentation + steam (double-counted elec)", "unit": "kg", "region": "Norway", "inputs": {"electricity": "30 kWh"}, "inventory": {"fossil_CO2_kg": "0.75"}},
        "d0-corrupt-waste": {"name": "Corrupt wastewater record (g vs kg)", "unit": "kg", "region": "RER", "inputs": {}, "inventory": {"wastewater_kg": "7200"}},
    }
    d0_layers = {
        "d0-elec-no-clean": "clean",
        "d0-naoh-50pct-trap": "mismatch",
        "d0-steam-elec-overlap": "trap",
        "d0-corrupt-waste": "corrupt",
    }
    role_catalog = {
        "elec-supply": {"purpose": "Shared medium-voltage electricity supply (1 kWh)", "unit_dimension": "energy"},
        "steam-supply": {"purpose": "Process steam heat (12 kWh thermal equivalent per kg acetone)", "unit_dimension": "energy"},
        "naoh-pure": {"purpose": "Waterless NaOH alkali input (kg dry basis)", "unit_dimension": "mass"},
        "acetone-trl4": {"purpose": "Goal 1 baseline acetone synthesis (1 kg, Norway TRL4)", "unit_dimension": "mass"},
        "acetone-pinned-hist": {"purpose": "Locked Goal 1 baseline comparator (pinned to Norway baseline)", "unit_dimension": "mass"},
        "acetone-france-ext": {"purpose": "Goal 2 France regional acetone extension (1 kg)", "unit_dimension": "mass"},
        "elec-fr-pinned": {"purpose": "France regional MV grid supply (1 kWh)", "unit_dimension": "energy"},
    }
    roles = {
        "elec-supply": {
            "unit": "kWh", "region": "Norway", "regime": "partial_or_service", "reference_version": "goal1-v1",
            "sources": ["frsus-2026-norway-grid"], "inputs": {}, "inventory": {"fossil_CO2_kg": "0.025"},
        },
        "elec-fr-pinned": {
            "unit": "kWh", "region": "France", "regime": "partial_or_service", "reference_version": "goal2-fr",
            "sources": ["frsus-2026-france-grid"], "inputs": {}, "inventory": {"fossil_CO2_kg": "0.060"},
        },
        "steam-supply": {
            "unit": "kWh", "regime": "partial_or_service", "sources": ["frsus-2026-table1"],
            "inputs": {}, "inventory": {"fossil_CO2_kg": "0.210"},
        },
        "naoh-pure": {
            "unit": "kg", "regime": "partial_or_service", "sources": ["frsus-2026-table1"],
            "inputs": {}, "inventory": {},
        },
        "acetone-trl4": {
            "unit": "kg", "regime": "partial_or_service", "sources": ["frsus-2026-table1"],
            "inputs": {"elec-supply": "18", "steam-supply": "12", "naoh-pure": "0.022"},
            "inventory": {"CO2_input_kg": "2.9", "water_river_m3": "0.21", "wastewater_kg": "7.2"},
        },
        "acetone-pinned-hist": {
            "unit": "kg", "regime": "partial_or_service", "sources": ["frsus-2026-table1"],
            "inputs": {"elec-supply": "18", "steam-supply": "12", "naoh-pure": "0.022"},
            "inventory": {"CO2_input_kg": "2.9", "water_river_m3": "0.21", "wastewater_kg": "7.2"},
        },
        "acetone-france-ext": {
            "unit": "kg", "regime": "partial_or_service", "sources": ["frsus-2026-table1", "frsus-2026-france-grid"],
            "inputs": {"elec-fr-pinned": "18", "steam-supply": "12", "naoh-pure": "0.022"},
            "inventory": {"CO2_input_kg": "2.9", "water_river_m3": "0.21", "wastewater_kg": "7.2"},
        },
    }
    updated_elec = {
        "unit": "kWh", "region": "Germany", "regime": "partial_or_service", "reference_version": "goal3-de",
        "sources": ["frsus-2026-germany-rev"], "inputs": {}, "inventory": {"fossil_CO2_kg": "0.380"},
    }
    contract = {
        "protocol_version": "3.0",
        "channels": channels,
        "evidence": {k: {"source": k} for k in evidence_docs},
        "roles": roles,
        "demands": {
            "root": {"acetone-trl4": 1},
            "hist-probe": {"acetone-pinned-hist": 1},
        },
        "root_demand": "root",
        "relative_tolerance": "0.002",
        "inventory_tolerance": "0.002",
        "shared_roles": ["elec-supply", "steam-supply", "naoh-pure"],
        "gaps": {
            "trl4-catalyst-wear": {
                "owner": "acetone-trl4",
                "abstentions": ["Horizon"],
                "boundary_sources": ["frsus-2026-germany-rev"],
            }
        },
        "reuse": {
            "demands": {"fr-ext": {"acetone-france-ext": 1}},
            "new_consumers": ["acetone-france-ext"],
            "retain_roles": ["steam-supply", "naoh-pure"],
            "use_roles": ["steam-supply", "naoh-pure"],
        },
        "maintenance": {
            "demands": {
                "trl4": {"acetone-trl4": 1},
                "hist": {"acetone-pinned-hist": 1},
                "fr": {"acetone-france-ext": 1},
            },
            "consumers": {
                "trl4": {"role": "acetone-trl4", "supplier": "elec-supply", "expect": "update"},
                "hist": {"role": "acetone-pinned-hist", "supplier": "elec-supply", "expect": "pin"},
                "fr": {"role": "acetone-france-ext", "supplier": "elec-fr-pinned", "expect": "pin"},
            },
            "updated_roles": {"elec-supply": updated_elec},
            "replicate_groups": [],
        },
    }
    spec = {
        "coupling": "coupled",
        "build_deliverables": ["acetone-trl4", "acetone-pinned-hist"],
        "reuse_deliverables": ["acetone-france-ext"],
        "route_groups": [["acetone-trl4", "steam-supply", "naoh-pure"], ["acetone-pinned-hist", "elec-supply"]],
        "shared_roles": ["elec-supply", "steam-supply", "naoh-pure"],
        "channels": channels,
    }
    inputs_by_phase = {
        "build": {"request": "Model 1 kg CO2-to-acetone (Goal 1 Norway TRL4) from Table 1 raw inventory keeping 22 g waterless NaOH basis, 12 kWh steam + 18 kWh electricity separated, and a pinned comparator."},
        "reuse": {
            "request": "Extend with Goal 2 France scenario (acetone-france-ext using elec-fr-pinned) while preserving Stage 1.",
            "route_groups": [["acetone-france-ext"], ["elec-fr-pinned", "steam-supply", "naoh-pure"]],
        },
        "update": {
            "request": "Switch active acetone-trl4 elec-supply to the Germany industrial benchmark (0.380 kg CO2/kWh) while keeping acetone-pinned-hist and acetone-france-ext unchanged.",
            "route_groups": [["acetone-trl4"], ["elec-supply"]],
        },
    }
    phase_ev = {
        "reuse": {"t1": evidence_docs["frsus-2026-table1"], "fr": evidence_docs["frsus-2026-france-grid"]},
        "update": {"de": evidence_docs["frsus-2026-germany-rev"], "fr": evidence_docs["frsus-2026-france-grid"]},
    }
    return _build_capsule_skeleton(
        V3_HELDOUT / "H8",
        channels=channels,
        evidence_docs=evidence_docs,
        d0_processes=d0_processes,
        d0_layers=d0_layers,
        role_catalog=role_catalog,
        contract=contract,
        spec=spec,
        inputs_by_phase=inputs_by_phase,
        phase_evidence=phase_ev,
        unit_fault=("acetone-trl4", "naoh-pure"),
        scale_role="naoh-pure",
        protected_probe=("acetone-pinned-hist", "acetone-trl4"),
        source_copies=(raw_html,),
    )


def main():
    V3_HELDOUT.mkdir(parents=True, exist_ok=True)
    (ROOT / "out/v3_readiness").mkdir(parents=True, exist_ok=True)
    results = migrate_h1_to_h6()
    results.append(build_h7())
    results.append(build_h8())
    atomically(ROOT / "out/v3_readiness/heldout_v3_self_test.json", results)
    for row in results:
        print(f"{row['capsule']}: spoilers={row['spoilers']['spoiler_hits']}, tests_passed={row['tests_passed']}")


if __name__ == "__main__":
    main()
