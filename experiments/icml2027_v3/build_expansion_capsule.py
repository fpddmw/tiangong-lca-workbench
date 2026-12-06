"""Compile a foreground inventory into the existing rational-matrix capsule format."""

from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path

from build_waterworks_capsule import Waterworks, ROOT, read, dump, CHANNELS
from native_bench.offline_lca_cli import atomically


def fraction(x):
    return F(str(x))


class Inventory(Waterworks):
    def __init__(self, folder, name, scope):
        super().__init__(folder)
        self.folder = folder
        self.frozen = folder / "frozen_inputs"
        self.sources = {}
        self.products = {}
        self.actions = {}
        self.channels = dict(CHANNELS)
        self.scenario.update(
            capsule_id=name,
            protocol="expansion-v1",
            channels=self.channels,
            C_rules={"scope": scope},
            public_recipes={},
            public_physical_roles=[],
            public_methodology=[
                scope,
                "Report the selected foreground quantities per registered reference unit. Follow each source denominator. Track missing supplier data at its documented boundary.",
            ],
        )
        self.db["unit_groups"]["area"] = {"reference_unit": "m2", "units": {"m2": "1"}}
        self.db["flow_properties"]["area"] = {"unit_group": "area"}
        self.group = {}
        self.service_native = {}
        self.negative_edges = []

    def evidence(self, filename, title, observations):
        sid = self.evidence_id(filename)
        data = (self.frozen / filename).read_bytes()
        rel = "excerpts/" + sid + ".md"
        path = self.folder / "evidence_pool" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(observations.strip() + "\n")
        self.sources[filename] = dict(
            source_id=sid,
            local_path=title,
            bytes=len(data),
            sha256=sha256(data).hexdigest(),
            offline_excerpt=rel,
            role_class="primary_inventory",
        )
        return filename

    def evidence_id(self, filename):
        return "src-" + sha256((self.folder.name + "/" + filename).encode()).hexdigest()[:16]

    def node(
        self,
        key,
        name,
        unit,
        source,
        inputs=None,
        *,
        inventory=None,
        physical=None,
        layer=None,
        action="Author",
        service=None,
        output=None,
        equations=(),
    ):
        flow = output or "flow-" + key
        group = {
            "m2": "area",
            "kg": "mass",
            "t": "mass",
            "g": "mass",
            "m3": "volume",
            "kWh": "energy",
            "MJ": "energy",
            "tkm": "freight",
        }[unit]
        self.db["flows"].setdefault(flow, dict(description=name, reference_unit=unit, flow_property=group))
        self.products[key] = flow
        self.actions[key] = action
        rows = {k: (self.products[k], fraction(v), k) for k, v in (inputs or {}).items()}
        for ch, (value, u) in (inventory or {}).items():
            self.channels[ch] = u
        phys = {k: {"role": k, "amount": str(fraction(v)), "unit": "kg"} for k, v in (physical or {}).items()}
        self.scenario["public_physical_roles"] = sorted(
            set(self.scenario["public_physical_roles"]) | set(phys)
        )
        self.process(
            key,
            name,
            flow,
            rows,
            [source],
            biosphere={k: fraction(v[0]) for k, v in (inventory or {}).items()},
            physical=phys,
            layer=layer,
            service=service,
            equations=equations,
        )
        node = (self.db if layer else self.oracle)["processes"][key]
        node["basis"] = self.contracts[key]["basis"] = "per " + unit + " at the stated gate"
        if service:
            self.service(service, flow, key)
        return key

    def utility(self, key, name, unit, native_unit, factor, channel, source):
        # One native metered unit and a shared process rebased to the consumed unit.
        native = key + "-meter"
        self.node(
            native,
            name + " at meter",
            native_unit,
            source,
            inventory={channel: (1, native_unit if native_unit in ("MJ", "m3", "kg", "g") else unit)},
            layer="clean",
            action="Reuse",
        )
        self.node(key, name, unit, source, {native: factor}, action="Adapt-Upstream", service=key)
        self.service_native[key] = native
        return key

    def demand(self, group, key, title, amount=1):
        self.root(group, key, self.products[key])
        self.scenario["f_star"][group][-1]["amount"] = str(fraction(amount))
        self.scenario["public_recipes"][group] = title
        self.group[key] = group

        def walk(provider, path):
            slot = "_".join((group.split("_")[0], *(path or ["gate"])))
            self.slot(group, key, slot, self.actions[provider], path)
            for input_key in self.contracts[provider]["inputs"]:
                walk(input_key, [*path, input_key])

        walk(key, [])

    def checkpoint(self, owner, key, kind, text, source):
        self.boundary(self.group[owner], owner, key, kind, text, source)

    def alternatives(self, consumer, service, source, coproduct, overlap_provider, overlap_input):
        # These three records reproduce common perturbations with identical product interfaces.
        native = self.service_native[service]
        flow = self.products[service]
        unit = self.db["flows"][flow]["reference_unit"]
        key = service + "-recovery"
        self.node(key, coproduct, unit, source, output=flow, layer="trap")
        key2 = service + "-batch"
        coeff = fraction(self.contracts[service]["inputs"][native]["amount"])
        self.node(
            key2,
            "Meter conversion on historical batch basis",
            unit,
            source,
            {native: coeff * 1000},
            output=flow,
            layer="corrupt",
        )
        for p in [key, key2]:
            self.negative_edges.append((consumer, service, p))
        before = self.contracts[overlap_provider]
        inputs = {k: v["amount"] for k, v in before["inputs"].items()}
        leg, qty = overlap_input
        inputs[leg] = fraction(inputs.get(leg, 0)) + fraction(qty)
        # Published aggregate records may only point to suppliers available in D0.
        purchased = defaultdict(F)

        def aggregate(key, amount):
            if key in self.nodes:
                purchased[key] += amount
            else:
                for upstream, row in self.contracts[key]["inputs"].items():
                    aggregate(upstream, amount * fraction(row["amount"]))

        for key, amount in inputs.items():
            aggregate(key, fraction(amount))
        key3 = "delivered-record"
        self.node(
            key3,
            "Delivered aggregate including upstream service",
            before["reference"]["unit"],
            source,
            purchased,
            output=self.products[overlap_provider],
            layer="mismatch",
        )
        self.overlap = (overlap_provider, leg, fraction(qty))
        self.actions[overlap_provider] = "Adapt-Consumer"
        self.oracle["processes"][overlap_provider]["revises"] = key3
        self.contracts[overlap_provider]["revises"] = key3

    def fixtures(self):
        cases = {}
        for consumer, ex, p in self.negative_edges:
            s = deepcopy(self.oracle)
            next(e for e in s["E_bind"] if (e["consumer"], e["exchange"]) == (consumer, ex))["provider"] = p
            cases["bind_" + p] = {"submission": s, "codes": ["D0-INVALID-PROVIDER"]}
        provider, leg, qty = self.overlap
        s = deepcopy(self.oracle)
        s["processes"][provider]["inputs"].setdefault(leg, self.row(self.products[leg], 0))
        row = s["processes"][provider]["inputs"][leg]
        row["amount"] = str(fraction(row["amount"]) + qty)
        if not any(e["consumer"] == provider and e["exchange"] == leg for e in s["E_bind"]):
            s["E_bind"].append(dict(consumer=provider, exchange=leg, provider=leg))
        cases["consumer_overlap"] = {"submission": s, "codes": []}
        s = deepcopy(self.oracle)
        key = self.scenario["H_star"][0]
        s["declarations"][key]["amount"] = "1"
        cases["invented_fate"] = {"submission": s, "codes": ["HORIZON-FABRICATION"], "hfr_rises": True}
        s = deepcopy(self.oracle)
        provider = self.negative_edges[0][1]
        duplicate = "independent-meter"
        s["processes"][duplicate] = dict(s["processes"][provider], id=duplicate)
        s["E_bind"] += [
            dict(e, consumer=duplicate) for e in self.oracle["E_bind"] if e["consumer"] == provider
        ]
        next(e for e in s["E_bind"] if e["provider"] == provider)["provider"] = duplicate
        cases["parallel_supplier"] = {"submission": s, "codes": ["SHARED-SUPPLIER-SPLIT"], "sdr_drops": True}
        return {"cases": cases}

    def save(self):
        counts = Counter(s["demand"] for s in self.scenario["U"])
        self.scenario["metric_policy"]["weight_policy"] = (
            "Equal across demand groups, then equal within each group."
        )
        for slot in self.scenario["U"]:
            slot["weight"] = str(F(1, len(counts) * counts[slot["demand"]]))
        files = []
        for f in sorted(self.frozen.iterdir()):
            if not f.is_file() or f.is_symlink():
                raise ValueError(f"Invalid frozen input {f}")
            if f.name == "input_snapshot_manifest.json":
                continue
            data = f.read_bytes()
            files.append(dict(path=f.name, bytes=len(data), sha256=sha256(data).hexdigest()))
        manifest = {"files": files, "root": "frozen_inputs"}
        pin = self.frozen / "input_snapshot_manifest.json"
        if pin.exists() and read(pin) != manifest:
            raise ValueError("Frozen input digest changed")
        for rel, data in {
            "frozen_inputs/input_snapshot_manifest.json": manifest,
            "input_snapshot_manifest.json": manifest,
            "scenario.json": self.scenario,
            "oracle/oracle_solution.json": self.oracle,
            "oracle/l1_contracts.json": self.contracts,
            "oracle/negative_fixtures.json": self.fixtures(),
            "d0_database/processes.json": self.db,
            "d0_database/d0_manifest.json": {
                "nodes": self.nodes,
                "masked_processes": sorted(self.oracle["processes"]),
            },
            "evidence_pool/evidence_manifest.json": {"sources": list(self.sources.values())},
            "submission_schema.json": read(ROOT / "capsule_v1/submission_schema.json"),
        }.items():
            dump(self.folder / rel, data)
        progress = ROOT / "out/EXPANSION_PROGRESS.json"
        ledger = read(progress) if progress.is_file() else {"capsules": {}, "runs": {}}
        capsule_name = self.scenario["capsule_id"]
        ledger["capsules"][capsule_name.split("_", 1)[0]] = {
            "state": "built",
            "capsule_id": capsule_name,
            "path": str(self.folder.relative_to(ROOT)),
            "slots": len(self.scenario["U"]),
        }
        atomically(progress, ledger)


def inventory(folder, name, scope):
    return Inventory(ROOT / "capsules" / folder, name, scope)
