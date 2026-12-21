"""Read-only audit primitives for frozen native Tiangong calculations. Stdlib only."""
import hashlib
import json
import math
import re
from collections import Counter, defaultdict

from project import child


def require(ok, where):
    if not ok:
        raise ValueError(where)


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-10)


def number(x):
    require(type(x) in (int, float) and math.isfinite(x), f"Invalid number {x!r}")
    return x


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Snapshot:
    """Never fall back to working files, even if they have the requested name."""
    def __init__(self, project, label):
        self.root = child(project / "trajectory", label)
        data = (self.root / "manifest.json").read_bytes()
        self.manifest = json.loads(data)
        require(self.manifest["label"] == label, label)
        self.files = self.manifest["files"]
        self.audit = {"manifest": sha(data), "inputs": {}}

    def blob(self, path):
        key = self.files[path]
        require(re.fullmatch("[0-9a-f]{64}", key), path)
        raw = child(self.root.parent / "_files", key).read_bytes()
        require(sha(raw) == key, f"SHA-256 mismatch: {path}")
        self.audit["inputs"][path] = key
        return raw

    def get(self, path, *, text=False):
        raw = self.blob(path)
        return raw.decode("utf-8") if text else json.loads(raw)

    def provenance(self):
        m = self.manifest
        raw = (self.root / "events.jsonl").read_bytes()
        require(sha(raw) == m["events_sha256"], str(self.root / "events.jsonl"))
        sessions = defaultdict(list)
        rows = raw.splitlines()
        require(len(rows) == m["count"], "event count")
        for n, line in enumerate(rows, 1):
            sessions[json.loads(line)["session"]].append(n)
        participants = {c["task"]: c["session"] for c in m["children"]}
        tasks = {}
        for name in m["tasks"]:
            base = f"runs/{name}/"
            decisions = self.get(base + "handoff.json").get("decisions", [])
            session = participants.get(name)
            positions = sessions.get(session, [])
            task = {"handoff": base + "handoff.json", "decision_topics": [
                str(item.get("topic") or item.get("category") or item.get("id") or "未命名")
                for item in decisions], "child_session": session,
                "child_event_count": len(positions),
                "child_event_span": [positions[0], positions[-1]] if positions else None}
            if base + "gate-report.json" in self.files:
                gate = self.get(base + "gate-report.json")
                paths = [p for p in self.files if p.startswith(base) and p.endswith("/evidence-anchors.json")]
                require(len(paths) == 1, f"anchor file: {base}")
                anchors = self.get(paths[0])["anchors"]
                bad = [i for i, a in enumerate(anchors)
                       if not a.get("source_sha256") or
                       self.files.get(base + a["source_relpath"]) != a["source_sha256"]]
                task.update(strict_ok=gate["ok"] and gate["checks"]["strict"],
                            datasets=gate["checks"]["dataset_count"], anchors=len(anchors),
                            anchor_file=paths[0], bad_source_indices=bad)
            tasks[name] = task
        return {"events": len(rows), "sessions": len(sessions), "tasks": tasks}


def equation(matrix, x, target, offset=None):
    """Return largest absolute and locally scaled errors. x = A x + y for this engine."""
    require(len(matrix) == len(target) and len(target) > 0, "row count")
    if offset is None:
        offset = [0.] * len(target)
    require(len(offset) == len(target), "offset length")
    errors = []
    for row, y, actual in zip(matrix, offset, target):
        require(len(row) == len(x), "column count")
        terms = [v * a for v, a in zip(row, x) if v]
        expected = math.fsum(terms + [number(y)])
        diff = number(abs(expected - number(actual)))
        errors.append((diff, diff / max(1., abs(y) + math.fsum(map(abs, terms)), abs(actual))))
    return {"abs": max(e[0] for e in errors), "scaled": max(e[1] for e in errors)}


def reference(flow):
    return flow["id"] + "@" + flow["version"]


def cutoffs(model):
    root = model["reference"]["instanceId"]
    exchanges = {(i["id"], e["id"]): e for i in model["instances"] for e in i["exchanges"]}
    rows = []
    for item in model["cutoffs"]:
        port = item["port"]
        if port["instanceId"] == root:
            e = exchanges[root, port["exchangeId"]]
            rows.append({"exchange": e["id"], "flow": reference(e["flow"]),
                         "direction": e["direction"], "amount": number(e["amount"]), "unit": e["unit"]})
    return rows


def contributions(prepared, x, cc):
    """Use compiler ports, never numeric or lexical sorting of instance IDs."""
    n = prepared["numeric"]
    weights, = [row for row, axis in zip(n["c"], n["methodAxes"]) if axis["id"] == cc]
    processes = {item["id"]: reference(item["process"]) for item in prepared["model"]["instances"]}
    result = defaultdict(float)
    for j, view in enumerate(n["views"]):
        process = processes[view["port"]["instanceId"]]
        result[process] += x[j] * math.fsum(w * row[j] for w, row in zip(weights, n["b"]) if w)
    return dict(result)


def native(snapshot, directory, record, methods):
    prefix = directory + "/output/"
    prepared = snapshot.get(prefix + "prepared.json")
    calc = snapshot.get(prefix + "result.json")
    lcia = snapshot.get(directory + "/calc_lcia.json")
    n = prepared["numeric"]
    name = record["case"]
    require(prepared["modelHash"] == calc["modelHash"] and
            calc["preparedArtifactSha256"] == snapshot.files[prefix + "prepared.json"], f"{name} binding")
    require(calc["completeLciaScores"] and record["complete"], f"{name} incomplete")
    require(len(n["views"]) == len(calc["x"]) and len(n["inventoryAxes"]) == len(calc["g"]),
            f"{name} axes")
    residuals = {k: equation(n[k], calc[x], calc[z], n["y"] if k == "a" else None)
                 for k, x, z in [("a", "x", "x"), ("b", "x", "g"), ("c", "g", "h")]}
    require(all(v["scaled"] <= 1e-9 for v in residuals.values()), f"{name} equations: {residuals}")
    axes = n["methodAxes"]
    items = {v["id"]: v for v in lcia["items"]}
    require(len(axes) == len(calc["h"]) == len(lcia["items"]) == lcia["count"] == len(methods)
            and {a["id"] for a in axes} == set(methods) == set(items) == set(record["ef31_25"]),
            f"{name} method coverage")
    vector = {}
    units = {}
    for axis, h in zip(axes, calc["h"]):
        key = axis["id"]
        item = items[key]
        require(reference(axis) == reference(item) and axis["unit"] == item["unit"]
                and close(h, number(item["amount"])) and close(h, number(record["ef31_25"][key])),
                f"{name} method/version/unit/value {key}")
        vector[key] = h
        units[key] = [axis["version"], axis["unit"]]
    root = cutoffs(prepared["model"])
    logged = Counter((a["flow_uuid"] + "@" + a["flow_version"], a["direction"], a["amount"])
                     for a in record["root_unlinked"])
    require(logged == Counter((a["flow"], a["direction"], a["amount"]) for a in root)
            and len(prepared["model"]["cutoffs"]) == record["cutoff_count"], f"{name} cutoff records")
    ref = n["reference"]
    require(math.isclose(math.fsum(n["y"]), record["amount"]), f"{name} demand")
    cc, = [k for k, label in methods.items() if label == "Climate change"]
    impacts = contributions(prepared, calc["x"], cc)
    require(close(math.fsum(impacts.values()), vector[cc]), f"{name} contributions")
    return vector, units, {"residuals": residuals, "root_cutoffs": root, "cutoffs": record["cutoff_count"],
                           "process_kg_co2e": impacts,
                           "reference": reference(ref["flow"]), "unit": ref["unit"],
                           "demand": record["amount"]}


def recompose(raw, terms):
    """Vectors must use the same LCIA method IDs, units and versions checked at input."""
    for amount, vector in terms:
        require(vector.keys() == raw.keys(), "inconsistent methods")
        number(amount)
    return {k: number(math.fsum([raw[k]] + [a * v[k] for a, v in terms])) for k in raw}


def check_vector(actual, expected, name):
    require(actual.keys() == expected.keys(), f"{name} methods")
    for k in actual:
        require(close(number(actual[k]), number(expected[k])), f"{name} {k}: {actual[k]} vs {expected[k]}")
    return max(abs(actual[k] - expected[k]) for k in actual)


def recompute(snapshot, work, data):
    methods = data["method_names"]
    cc, = [k for k, label in methods.items() if label == "Climate change"]
    raw, cases, closed = {}, {}, {}
    units = None
    for group in ("basis_results", "model_results"):
        for name, record in data[group].items():
            require(record["case"] == name and name not in raw, name)
            raw[name], current, cases[name] = native(snapshot, work + "/calc_runs/" + name, record, methods)
            require(units is None or units == current, f"{name} inconsistent LCIA method units/versions")
            units = current
    require(data["closed_ef31_25"].keys() == data["fold_logs"].keys() == data["model_results"].keys(),
            "calculation sets")
    for name, logs in data["fold_logs"].items():
        terms, used = [], defaultdict(float)
        available = defaultdict(float)
        for row in cases[name]["root_cutoffs"]:
            if row["unit"] == "kg":
                available[row["flow"]] += row["amount"]
        for row in logs:
            basis = row["basis"]
            require(basis in data["basis_results"] and cases[basis]["unit"] == "kg"
                    and cases[basis]["demand"] == 1 and row["amount"] > 0, f"{name} basis {basis}")
            used[row["flow"]] += row["amount"]
            require(used[row["flow"]] <= available[row["flow"]] + 1e-8, f"{name} over-fold {row['flow']}")
            require(close(number(row["cc_added"]), raw[basis][cc] * row["amount"]), f"{name} fold log")
            for process, value in cases[basis]["process_kg_co2e"].items():
                totals = cases[name]["process_kg_co2e"]
                totals[process] = totals.get(process, 0) + value * row["amount"]
            terms.append((row["amount"], raw[basis]))
        closed[name] = recompose(raw[name], terms)
        require(close(math.fsum(cases[name]["process_kg_co2e"].values()), closed[name][cc]),
                f"{name} contributions after folding")
        cases[name]["fold_max_diff"] = check_vector(closed[name], data["closed_ef31_25"][name], name)
        cases[name]["folded_kg"] = dict(used)
    return raw, closed, cases, units


if __name__ == "__main__":
    # Historical callers ran this module as a command. Never silently pass.
    from production_audit import main
    main()
