"""Export a positively selected agent input and audit the bytes it can see."""

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

FORBIDDEN = re.compile(
    rb'"layer"\s*:\s*"(?:corrupt|trap|mismatch)"|masked_processes|historical_error_reconstruction|'
    rb'\bH_star\b|allowed_roles|Remove 30 tkm|0\.0377892|can_add_to_fossil_CO2|oracle_solution|'
    rb'required_provider_roles|l1_contracts|review_provenance|private_eval|oracle_version', re.I)
# The archived ILCD contains this numeral twice. Pin the whole source body, path and count.
RAW_EXCEPTION = ("d0_public/readbacks/26fd39e3.json",
                 "4e53c315bd4c91cb32e5e1ff4bf3759710087dcf850e2e249a95bfc69b8c7893")
# Operational adoption and cross-route repair decisions are excluded from sourced text extracts.
DECISION = re.compile(r'采用|剔|扣减|去重|双计|陷阱|拒用|修正|重指向|不得|唯一|已闭合|分支结构|G1|'
                      r'\b(?:oracle|dedup|reject|trap|recommended|canonical|correction)\b', re.I)


def load(path):
    return json.loads(path.read_bytes())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8")


def verify(public):
    result = {"files": 0, "spoiler_hits": 0, "pinned_raw_occurrences": 0}
    if public.is_symlink() or not public.is_dir():
        raise ValueError("Expected a real public view directory")
    for path in sorted(public.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Public symlink: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Public special file: {path}")
        rel = path.relative_to(public).as_posix()
        raw = path.read_bytes()
        candidates = FORBIDDEN.findall(raw) + FORBIDDEN.findall(rel.encode())
        # Also inspect decoded JSON, so Unicode escaping does not conceal an evaluator key.
        if path.suffix == ".json":
            decoded = json.dumps(load(path), ensure_ascii=False).encode()
            decoded_count = len(FORBIDDEN.findall(decoded))
            if decoded_count > len(candidates):
                raise ValueError(f"Escaped spoiler in {rel}")
        if candidates and (rel, digest(raw)) == RAW_EXCEPTION and candidates == [b"0.0377892"] * 2:
            result["pinned_raw_occurrences"] += len(candidates)
        elif candidates:
            raise ValueError(f"Public spoiler in {rel}: {candidates!r}")
        result["files"] += 1
    return result


def task_spec(scenario, flows):
    c1 = scenario["capsule_id"] == "SCM-Closure-Pilot-v1"
    result = {
        **{key: scenario[key] for key in ("capsule_id", "schema_version", "channels", "f_star")},
        "flow_catalog_summary": {key: {"name": row.get("description") or key, "reference_unit": row["reference_unit"]}
                                 for key, row in flows.items()},
        "provider_roles": sorted(item["provider_role"] for group in scenario["f_star"].values() for item in group),
        "U": [{"id": item["id"], "demand": item["demand"]} for item in scenario["U"]],
        "demand_groups": list(scenario["f_star"]),
        "M_shared": {service: {"flows": rule["flows"]} for service, rule in scenario["M_shared"].items()},
        "candidate_checkpoints": sorted(set(scenario["B_purpose"].get("candidate_checkpoints",
            scenario["B_purpose"]["declarations"])) | ({"clay_raw_extraction", "clay_kiln_drying_gas",
            "limestone_quarry_water", "ppc_pozzolan_freight", "blended_finish_grinding"} if c1 else set())),
        "demand_recipes": {
            "D1_LC3_1000kg": {"clinker_kg": 500, "finished_calcined_clay_kg": 300,
                             "limestone_powder_kg": 150, "gypsum_kg": 50},
            "D2_FlyAsh_Cement_Consumers": {"consumer_batches_kg": {"dbb39d41": 1000, "26fd39e3": 1000},
                                          "fly_ash_kg_per_consumer": 300,
                                          "blended_substitution": "Replace an equal mass of limestone feed."},
            "D3_Pozzolan_RCF_RHA_Portfolio": {"natural_pozzolan_kg": 1, "recycled_concrete_fines_kg": 1,
                                             "rice_husk_ash_kg": 1},
        },
        "physical_row_roles": ["waste_entry", "vapour_output", "untreated_waste_output", "coproduct",
                               "zero_allocated_coproduct", "solid_reject", "moisture_input",
                               "elementary_fuel", "mineral_resource", "ash_at_recovery_gate"],
        "methodology": [
            "Apply ISO 14040/14044 goal, scope, inventory and transparent allocation principles.",
            "Conserve mass, water and carbon within the stated physical boundary.",
            "Normalize exchanges to registered flow reference units and document dry or wet basis.",
            "Audit provider technology, co-products and unit-denominator consistency.",
            "Reconcile upstream and downstream freight or grinding before adding burdens.",
            "Apply waste-entry CutOff where the method supports zero-burden secondary waste.",
            "Declare Horizon where treatment or other background quantities are unsupported. Audit overlap with reported summary shares.",
            "Unify shared utilities across routes and select one provider per exchange.",
        ],
    }
    if not c1:
        result["demand_recipes"] = scenario.get("public_recipes", {})
        result["physical_row_roles"] = scenario.get("public_physical_roles", [])
    if "public_methodology" in scenario:
        result["methodology"] = scenario["public_methodology"]
    return result


def evidence_view(capsule, public, hidden_ids):
    location = capsule / "evidence_pool"
    result = []
    hidden = re.compile(r"(?<![a-zA-Z0-9_-])(?:" + "|".join(map(re.escape, sorted(hidden_ids))) +
                        r")(?![a-zA-Z0-9_])", re.I)
    for entry in load(location / "evidence_manifest.json")["sources"]:
        row = {key: entry[key] for key in ("source_id", "sha256", "bytes")}
        source_name = Path(entry["local_path"])
        if source_name.suffix == ".json":
            title = re.sub(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "", source_name.stem, flags=re.I)
            title = re.sub(r"[0-9a-f]{8}", "", title, flags=re.I).strip("-_")
            area = entry["local_path"].split("/scm/")[-1].split("/")[0]
            row["name"] = f"{area}: {title}" if area != source_name.name else title
        else:
            row["name"] = source_name.name
        if "offline_excerpt" in entry:
            source = location / entry["offline_excerpt"]
            lines = source.read_text(encoding="utf-8").splitlines()
            kept = []
            for line in lines:
                if "2022 年供水量 kg" in line:
                    kept.append('Historical transcription from the annual output comment: “2022 年供水量 kg”.')
                if source.name == "scm-9ff67a69ae761816.md":
                    # Preserve the archived observations while keeping the resolved provider derivation in the vault.
                    cells = line.strip().split("|")
                    if len(cells) < 6:
                        continue
                    line = "|".join(cells[:4]) + "|"
                if hidden.search(line) or DECISION.search(line) or FORBIDDEN.search(line.encode()) or "file://" in line or "/Users/" in line:
                    continue
                if line.strip():
                    kept.append(line)
            data = ("\n".join(kept).strip() + "\n").encode()
            rel = f"extracts/{row['source_id']}.md"
            dest = public / "evidence_public" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            row.update(extract=rel, extract_sha256=digest(data), extract_type="selected_source_text")
        result.append(row)
    dump(public / "evidence_public/evidence_index.json", {"sources": result})


def export(capsule, out):
    capsule, out = capsule.resolve(), out.resolve()
    if out == capsule or capsule in out.parents or out in capsule.parents:
        raise ValueError("Views must be separate from the source capsule")
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(dir=out, prefix=".stage-") as tmp:
        stage = Path(tmp)
        public = stage / "public_task"
        public.mkdir()
        schema = load(capsule / "submission_schema.json")
        evidence = load(capsule / "evidence_pool/evidence_manifest.json")
        source = {"enum": sorted(row["source_id"] for row in evidence["sources"])}
        schema["properties"]["declarations"]["additionalProperties"]["properties"]["source"] = {
            "oneOf": [source, {"type": "array", "minItems": 1, "items": source}]}
        dump(public / "submission_schema.json", schema)
        database = load(capsule / "d0_database/processes.json")
        if "c92e5a56" in database["flows"]:
            conditioned = database["flows"]["c92e5a56"]
            database["flows"]["89823741"] = dict(conditioned, description="Moisture-conditioned clay feed (alternate identifier)")
            database["flow_equivalences"].update({"c92e5a56": ["89823741"], "89823741": ["c92e5a56"]})
        dump(public / "task_spec.json", task_spec(load(capsule / "scenario.json"), database["flows"]))
        # Exchange data and registry exact values are available. The scoring manifest is never copied.
        fields = ("processes", "fixed_bindings", "flows", "flow_properties", "unit_groups", "flow_equivalences")
        dump(public / "d0_public/processes.json", {field: database[field] for field in fields})
        index = {}
        (public / "d0_public/readbacks").mkdir()
        scoring_db = load(capsule / "d0_database/d0_manifest.json")
        entries = scoring_db["nodes"]
        for key, entry in entries.items():
            row = {"name": database["processes"][key]["name"],
                   "reference": database["processes"][key]["reference"]}
            if "readback" in entry:
                source = capsule / "d0_database" / entry["readback"]
                rel = f"readbacks/{key}.json"
                data = source.read_bytes()
                (public / "d0_public" / rel).write_bytes(data)
                row.update(readback=rel, sha256=digest(data))
            index[key] = row
        dump(public / "d0_public/index.json", {"nodes": index})
        dump(public / "d0_public/historical_notes.json", scoring_db.get("historical_notes", {
            "5c69ffe0": {"annual_output_comment": "2022 年供水量 kg", "recorded_output_amount": "51198000000",
                         "output_flow": "3a8411b6"},
            "26fd39e3": {"historical_electricity_record": {"amount": "37.8", "unit": "MJ/kg"}},
        } if "26fd39e3" in entries else {}))
        evidence_view(capsule, public, scoring_db["masked_processes"])
        private = stage / "private_eval"
        private.mkdir(mode=0o700)
        paths = ("scenario.json", "oracle/oracle_solution.json", "d0_database/d0_manifest.json")
        dump(private / "references.json", {"capsule": str(capsule), "files": [
            {"path": name, "sha256": digest((capsule / name).read_bytes())} for name in paths]})
        audit = verify(public)
        for name in ("public_task", "private_eval"):
            dest = out / name
            previous = stage / f"previous-{name}"
            if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
                raise ValueError(f"Expected real directory at {dest}")
            if dest.exists():
                dest.rename(previous)
            try:
                (stage / name).rename(dest)
            except OSError:
                if previous.exists():
                    previous.rename(dest)
                raise
    audit["d0_nodes"] = len(index)
    audit["evidence_sources"] = len(load(out / "public_task/evidence_public/evidence_index.json")["sources"])
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capsule", type=Path, default=Path("capsule_v1"))
    parser.add_argument("--out-dir", type=Path, default=Path("work_views"))
    parser.add_argument("--verify-no-leak", action="store_true")
    args = parser.parse_args()
    if args.verify_no_leak and (args.out_dir / "public_task").exists():
        # Audit an existing view before replacing it to make injected leaks visible.
        verify(args.out_dir / "public_task")
    audit = export(args.capsule, args.out_dir)
    if args.verify_no_leak:
        verify(args.out_dir / "public_task")
    print(json.dumps(audit, sort_keys=True))


if __name__ == "__main__":
    main()
