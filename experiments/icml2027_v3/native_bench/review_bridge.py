"""Freeze reviewer packets, project physical facts and gate independent dispositions."""

import hashlib
import json
from fractions import Fraction
from pathlib import Path

from .assembly_precheck import load, unit_amount


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def immutable(directory, stem, body):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    digest = sha(body)
    path = directory / f"{stem}-{digest}.json"
    if path.exists():
        if path.is_symlink() or path.read_bytes() != body:
            raise ValueError("Frozen packet digest mismatch")
    else:
        with path.open("xb") as fd:
            fd.write(body)
        path.chmod(0o400)
    return path, digest


def strip_cot(value):
    if isinstance(value, dict):
        return {key: strip_cot(item) for key, item in value.items()
                if key.casefold() not in {"author_rationale", "author_cot", "chain_of_thought", "reasoning_trace"}}
    if isinstance(value, list):
        return [strip_cot(item) for item in value]
    return value


def project(candidate, public, bindings):
    database = load(public / "d0_public/processes.json")
    index = load(public / "d0_public/index.json")["nodes"]
    channels = load(public / "task_spec.json")["channels"]
    ledger = {"mass_kg": {"input": Fraction(), "output": Fraction()},
              "water_kg": {"input": Fraction(), "output": Fraction()},
              "carbon_kg": {"input": Fraction(), "output": Fraction()}}
    rows = []
    errors = []
    for section, fields in (("reference", {"reference": candidate.get("reference")}),
                            ("input", candidate.get("inputs", {})), ("physical", candidate.get("physical", {})),
                            ("biosphere", candidate.get("biosphere", {}))):
        for exchange, row in fields.items():
            try:
                channel = row.get("channel")
                amount, ref_unit = unit_amount(row, database, channels.get(channel))
                flow = database["flows"].get(row.get("flow"), {})
                group = database["flow_properties"].get(flow.get("flow_property"), {})
                label = " ".join((exchange, str(row.get("role", "")), flow.get("description", ""))).lower()
                direction = {"reference": "output", "input": "input"}.get(section)
                if section == "physical":
                    role_name = str(row.get("role", "")).strip()
                    if role_name in {"vapour_output", "untreated_waste_output", "coproduct",
                                     "zero_allocated_coproduct", "solid_reject"}:
                        direction = "output"
                    elif role_name in {"waste_entry", "moisture_input", "elementary_fuel",
                                       "mineral_resource", "ash_at_recovery_gate"}:
                        direction = "input"
                    elif any(word in label for word in ("output", "coproduct", "reject", "vapour", "effluent")):
                        direction = "output"
                    elif any(word in label for word in ("input", "entry", "resource", "fuel", "ash_at_recovery")):
                        direction = "input"
                is_water = any(word in label for word in ("water", "vapour", "effluent"))
                explicit_water_input = any(k in candidate.get("inputs", {}) for k in ("water", "conditioning_water"))
                memo = section == "physical" and row.get("role") == "moisture_input" and explicit_water_input
                if direction and ref_unit == "kg" and not memo:
                    ledger["mass_kg"][direction] += amount
                    if is_water:
                        ledger["water_kg"][direction] += amount
                if channel == "fossil_CO2_kg":
                    ledger["carbon_kg"]["output"] += amount * Fraction(12, 44)
                if channel == "freshwater_m3":
                    ledger["water_kg"]["input"] += amount * 1000
                rows.append({"section": section, "exchange": exchange, "flow": row.get("flow"),
                             "unit": ref_unit, "amount": str(amount), "flow_property": flow.get("flow_property"),
                             "unit_group": group.get("unit_group"), "direction": direction, "memo": memo})
            except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError) as exc:
                errors.append({"section": section, "exchange": exchange, "reason": str(exc)})
    reference = next((Fraction(row["amount"]) for row in rows if row["section"] == "reference"), Fraction())
    if reference <= 0:
        errors.append({"section": "reference", "reason": "No positive reference output"})
    else:
        for row in rows:
            row["amount_per_reference"] = str(Fraction(row["amount"]) / reference)
    summary = {name: {**{side: str(value) for side, value in values.items()},
                      "observed_residual": str(values["input"] - values["output"])} for name, values in ledger.items()}
    linked = {edge["provider"]: index[edge["provider"]] for edge in bindings
              if edge["consumer"] == candidate["id"] and edge["provider"] in index}
    return {"reference_basis": candidate.get("basis"), "physical_basis": candidate.get("physical_basis", {}),
            "reference_output": str(reference), "rows": rows, "ledger": summary, "projection_errors": errors, "linked_background": linked,
            "scope": "Harness-computed raw sum of kg-unit rows only; m3/MJ unit bridges, fuels, and calcination raw meals naturally differ in raw kg. Workers cannot edit this projection."}


def freeze(candidate, bindings, public, private_dir, packet_dir, *, enable_cot_strip_and_python_gate):
    _, candidate_digest = immutable(private_dir, "candidate", canonical(candidate))
    visible = strip_cot(candidate) if enable_cot_strip_and_python_gate else candidate
    info = {"candidate_sha256": candidate_digest, "candidate": visible,
            "projection": project(visible, public, bindings)}
    packet, digest = immutable(packet_dir, "packet", canonical(info))
    return packet, digest


def review(driver, session, packet, digest, *, enable_cot_strip_and_python_gate):
    frozen = packet.read_bytes()
    expected = sha(frozen)
    if expected != digest:
        raise ValueError("Reviewer packet failed integrity check")
    tools = session.tools_profile
    before = tools.check_count(digest)
    request = {"phase": "review", "packet": packet.name, "packet_sha256": digest,
               "frozen_packet": json.loads(frozen),
               "instruction": "Inspect quantitative evidence from this frozen packet and give an actionable disposition."}
    receipt = driver.send_turn(session, request)
    rejected_attempts = 0
    if enable_cot_strip_and_python_gate and tools.check_count(digest) == before:
        rejected_attempts += 1
        receipt = driver.send_turn(session, {**request, "phase": "review_check_required",
                                    "instruction": "Execute a quantitative local_check for this frozen packet before returning a disposition."})
    calls = tools.check_count(digest) - before
    disposition = receipt.value.get("disposition")
    findings = receipt.value.get("findings", [])
    if not isinstance(findings, list):
        findings = []
    if sha(packet.read_bytes()) != expected:
        raise ValueError("Reviewer packet changed during review")
    if (enable_cot_strip_and_python_gate and not calls) or disposition not in ("adopt", "return"):
        disposition = "return"
        findings = ["A verified local check and a valid disposition are required."]
    return {"disposition": disposition, "findings": [str(x)[:500] for x in findings[:5]],
            "local_check_calls": calls, "rejected_attempts": rejected_attempts, "packet_sha256": digest,
            "candidate_sha256": json.loads(frozen)["candidate_sha256"]}


def delta(contract, round_number, result):
    if round_number not in (1, 2):
        raise ValueError("Maximum of three rounds per author contract")
    return {"phase": "author_revision", "contract": contract, "round": round_number + 1,
            "candidate_sha256": result["candidate_sha256"], "packet_sha256": result["packet_sha256"],
            "findings": result["findings"][:5],
            "instruction": "Repair only the cited physical or evidence issues in the existing contract."}
