"""Read native Runs or an explicit delivery plan. No discovery, execution or writes to projects."""

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from lca_checks import number, reference, require
from production_release import safe


def unique(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, f"duplicate JSON key {k}")
        out[k] = v
    return out


def port(p):
    return str(p["instanceId"]) + "/" + str(p["exchangeId"])


def validate_numeric(n, r):
    residuals = {}
    for k, x, z in (("a", "x", "x"), ("b", "x", "g"), ("c", "g", "h")):
        matrix = n[k]
        require(len(matrix) == len(r[z]) > 0 and len(r[x]) > 0, k + " shape")
        if k == "a":
            require(len(n["y"]) == len(matrix), "demand shape")
        worst = 0
        for i, (row, actual) in enumerate(zip(matrix, r[z])):
            require(len(row) == len(r[x]), k + " width")
            terms = [number(a) * number(b) for a, b in zip(row, r[x])]
            if k == "a":
                terms.append(number(n["y"][i]))
            residual = abs(math.fsum(terms) - number(actual))
            scale = max(abs(actual), math.fsum(map(abs, terms)))
            require(residual <= 1e-9 * scale, f"equation {k} row {i}")
            worst = max(worst, residual)
        residuals[k] = worst
    return residuals


def check_graph(m):
    exchanges = {}
    processes = {}
    for i in m["instances"]:
        require(i["id"] not in processes, "duplicate process instance")
        processes[i["id"]] = reference(i["process"])
        for e in i["exchanges"]:
            p = str(i["id"]) + "/" + str(e["id"])
            require(p not in exchanges, "duplicate port")
            exchanges[p] = e
    require(port(m["reference"]) in exchanges, "missing reference port")
    linked = set()
    adjacent = defaultdict(set)
    for link in m["connections"]:
        a, b = link["supplier"], link["consumer"]
        x, y = exchanges[port(a)], exchanges[port(b)]
        require(
            reference(x["flow"]) == reference(y["flow"])
            and x["unit"] == y["unit"]
            and x["direction"] != y["direction"],
            "connection " + port(a) + " " + port(b),
        )
        linked.update((port(a), port(b)))
        adjacent[b["instanceId"]].add(a["instanceId"])
    reached = set()
    todo = [m["reference"]["instanceId"]]
    while todo:
        i = todo.pop()
        if i not in reached:
            reached.add(i)
            todo.extend(adjacent[i])
    cutoffs = {}
    for item in m["cutoffs"]:
        key = port(item["port"])
        require(
            key not in cutoffs and key not in linked,
            "duplicate or linked cutoff " + key,
        )
        cutoffs[key] = exchanges[key]
    unresolved = [
        key
        for key, v in exchanges.items()
        if key not in linked
        and key not in cutoffs
        and key != port(m["reference"])
        and v.get("kind") in ("Product flow", "Waste flow")
    ]
    return dict(
        processes=processes,
        unreachable=sorted(set(processes) - reached),
        cutoffs=cutoffs,
        unlinked=unresolved,
    )


def inspect(load, layout, ledger=None):
    """load(relative name) returns exact bytes. Also used with frozen blobs."""
    require(layout in ("native", "flat"), "layout")
    prefix = "output/" if layout == "native" else ""
    raw = load(prefix + "prepared.json")
    prepared = json.loads(raw, object_pairs_hook=unique)
    calc = json.loads(load(prefix + "result.json"), object_pairs_hook=unique)
    lcia = json.loads(
        load("calc_lcia.json" if prefix else "lcia_25.json"), object_pairs_hook=unique
    )
    require(
        calc["preparedArtifactSha256"] == sha256(raw).hexdigest()
        and calc["modelHash"] == prepared["modelHash"],
        "wrong prepared/result binding",
    )
    require(calc["completeLciaScores"] is True, "incomplete calculation")
    items = lcia if isinstance(lcia, list) else lcia["items"]
    if isinstance(lcia, dict):
        require(lcia["count"] == len(items), "LCIA count")
    values = {a["id"]: a for a in items}
    n, m = prepared["numeric"], prepared["model"]
    axes = n["methodAxes"]
    require(
        len(set(a["id"] for a in axes))
        == len(axes)
        == len(values)
        == len(items)
        == len(calc["h"])
        > 0,
        "method coverage",
    )
    require(
        len(n["views"]) == len(calc["x"]) and len(n["inventoryAxes"]) == len(calc["g"]),
        "numeric axes",
    )
    graph = check_graph(m)
    require(
        len({port(x["port"]) for x in n["views"]}) == len(n["views"]),
        "duplicate numeric view",
    )
    require(
        [v["port"] for v, y in zip(n["views"], n["y"]) if y] == [m["reference"]],
        "demand reference mismatch",
    )
    out = dict(
        graph=graph,
        reference=n["reference"],
        demand=math.fsum(n["y"]),
        residuals=validate_numeric(n, calc),
        axes={},
    )
    if ledger is not None:
        require(isinstance(ledger, dict), "invalid numerical ledger")
        require(set(ledger) == set(values), "declared axis coverage")
    for axis, h, row in zip(axes, calc["h"], n["c"]):
        mid = axis["id"]
        v = values[mid]
        require(
            reference(v) == reference(axis)
            and axis["unit"] == v["unit"]
            and math.isclose(h, number(v["amount"]), rel_tol=1e-9),
            "LCIA " + mid,
        )
        flows = [(j, c * g) for j, (c, g) in enumerate(zip(row, calc["g"])) if c and g]
        processes = defaultdict(float)
        for j, (view, x) in enumerate(zip(n["views"], calc["x"])):
            pid = graph["processes"][view["port"]["instanceId"]]
            processes[pid] += x * math.fsum(c * b[j] for c, b in zip(row, n["b"]) if c)
        ranked = sorted(processes.items(), key=lambda pair: -abs(pair[1]))
        gross = math.fsum(abs(v) for v in processes.values())
        item = dict(
            version=axis["version"],
            unit=axis["unit"],
            native=h,
            active_flows=len(flows),
            zero=None
            if h
            else (
                "no_factor"
                if not any(row)
                else "no_active_inventory"
                if not flows
                else "cancellation"
            ),
            processes=ranked,
            top_share_abs=abs(ranked[0][1]) / gross if gross else None,
            leading_flows=[
                dict(axis=n["inventoryAxes"][i], amount=t)
                for i, t in sorted(flows, key=lambda pair: -abs(pair[1]))[:5]
            ],
        )
        if ledger is not None:
            d = ledger[mid]
            require(
                re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,89}", mid)
                and set(d) <= {"unit", "version", "terms", "amount"},
                "invalid ledger axis",
            )
            require(
                d["unit"] == axis["unit"] and d["version"] == axis["version"],
                "declared version/unit " + mid,
            )
            terms = d.get("terms", [])
            require(isinstance(terms, list), "invalid adjustment list")
            ids = set()
            for t in terms:
                require(t["id"] and t["id"] not in ids, "repeated term " + mid)
                require(
                    re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,89}", t["id"])
                    and set(t) <= {"id", "amount", "port"},
                    "invalid term fields",
                )
                ids.add(t["id"])
                if "port" in t:
                    require(
                        t["port"] in graph["cutoffs"], "unknown cutoff " + t["port"]
                    )
            total = math.fsum([h] + [number(t["amount"]) for t in terms])
            require(
                math.isclose(total, number(d["amount"]), rel_tol=1e-9),
                "declared value mismatch " + mid,
            )
            item.update(declared=d["amount"], terms=terms, residual=d["amount"] - total)
        out["axes"][mid] = item
    out["review"] = dict(
        zeros=[k for k, v in out["axes"].items() if v["zero"]],
        unmapped_cutoffs={
            k: sorted(
                set(graph["cutoffs"]) - {t.get("port") for t in v.get("terms", [])}
            )
            for k, v in out["axes"].items()
            if graph["cutoffs"]
        },
        inactive_inventory=[
            ax
            for i, ax in enumerate(n["inventoryAxes"])
            if calc["g"][i] and not any(r[i] for r in n["c"])
        ],
    )
    return out


def portfolio(cases):
    users = defaultdict(set)
    attributes = defaultdict(dict)
    for key, r in cases.items():
        for pid in r["graph"]["processes"].values():
            users[pid].add(key)
        for name, value in r.get("assumptions", {}).items():
            attributes[name][key] = value
    return dict(
        shared_processes={
            p: sorted(keys) for p, keys in users.items() if len(keys) > 1
        },
        assumptions={
            name: dict(
                values=v,
                missing=sorted(set(cases) - v.keys()),
                different=len(set(json.dumps(x, sort_keys=True) for x in v.values()))
                > 1,
            )
            for name, v in attributes.items()
        },
    )


def background(paths, inventory=()):
    """Compare only explicitly selected peers. Read paired TianGong get-result exports."""
    rows = []
    seen = set()
    pairs = {}
    for path in inventory:
        raw = json.loads(path.read_bytes(), object_pairs_hook=unique)
        src = reference(raw["source"])
        require(
            raw["complete"] is True
            and src not in pairs
            and len(raw["data"]["items"]) == raw["data"]["nonzeroCount"],
            "incomplete or duplicate inventory",
        )
        pairs[src] = raw
    groups = defaultdict(list)
    for path in paths:
        data = json.loads(path.read_bytes(), object_pairs_hook=unique)
        src = reference(data["source"])
        require(
            src not in seen and data["complete"] is True,
            "duplicate or incomplete background " + src,
        )
        seen.add(src)
        ref = data["data"]["result"]["quantitativeReference"]
        amount = number(ref["value"])
        require(amount > 0, "reference quantity")
        unit = ref["unit"]["name"]
        paired = pairs.pop(src, None)
        details = None
        if paired:
            require(
                paired["publication"] == data["publication"]
                and paired["data"]["result"] == data["data"]["result"],
                "inventory publication mismatch",
            )
            flows = paired["data"]["items"]
            details = dict(count=len(flows), directions={}, water_candidates=[])
            for f in flows:
                key = f["key"]
                direction = key["direction"]
                details["directions"][direction] = (
                    details["directions"].get(direction, 0) + 1
                )
                if re.search(r"water|水", key.get("flowName") or "", re.I):
                    details["water_candidates"].append(
                        dict(key=key, per_unit=number(f["amount"]) / amount)
                    )
        scores = {}
        for hit in data["data"]["impacts"]:
            m = hit["method"]
            key = reference(m)
            require(key not in scores, "duplicate impact")
            value = number(hit["amount"]) / amount
            scores[key] = dict(value=value, unit=m["unit"])
            groups[(key, m["unit"], unit, ref.get("direction"))].append((src, value))
        require(scores, "empty background")
        rows.append(
            dict(
                process=src,
                path=str(path),
                reference=ref,
                impacts_per_unit=scores,
                inventory=details,
                publication=data.get("publication"),
            )
        )
    require(not pairs, "inventory without corresponding LCIA")
    ratios = []
    for (method, impact, unit, direction), v in groups.items():
        nonzero = [abs(x) for _, x in v if x]
        ratios.append(
            dict(
                method=method,
                unit=impact,
                per=unit,
                direction=direction,
                values=dict(v),
                missing=sorted(seen - set(s for s, _ in v)),
                zeros=[s for s, x in v if not x],
                magnitude_ratio=max(nonzero) / min(nonzero)
                if len(nonzero) > 1
                else None,
            )
        )
    return dict(
        backgrounds=rows,
        comparisons=ratios,
        scope="LCIA exports, check equivalence and inventory independently",
    )


def table(cases):
    lines = [
        "| Product | Stage | Scenario | Case | Method | Version | Unit | Native | Adjustment | Declared |",
        "|---|---|---|---|---|---|---|---:|---:|---:|",
    ]
    for key, r in cases.items():
        for mid, a in r["axes"].items():
            fields = [r.get(k, "") for k in ("product", "stage", "scenario")] + [
                key,
                mid,
                a["version"],
                a["unit"],
                a["native"],
                math.fsum(t["amount"] for t in a["terms"]) if "terms" in a else "—",
                a.get("declared", "—"),
            ]
            lines.append(
                "| "
                + " | ".join(
                    str(x).replace("|", "\\|").replace("\n", " ") for x in fields
                )
                + " |"
            )
    return "\n".join(lines) + "\n"


def installed_methods():
    """Use verified identities from the installed engine, not cache filenames."""
    lca_bin = os.environ.get("TIANGONG_LCA_BIN", "").strip() or "tiangong-lca"
    raw = subprocess.run(
        [lca_bin, "setup", "model-calculation", "--check", "--json"],
        capture_output=True,
        text=True,
    )
    require(
        raw.returncode == 0,
        "native setup check failed: run tiangong-lca setup model-calculation --check --json",
    )
    data = json.loads(raw.stdout)["data"]
    manifest = json.loads(
        (Path(data["staticCache"]) / "lciamethods/cache_manifest.json").read_bytes()
    )
    require(manifest["release_ready"] is True, "unverified method manifest")
    methods = [
        dict(id=m["method_id"], version=m["method_version"])
        for m in manifest["methods"]
    ]
    require(
        len({m["id"] for m in methods}) == len(methods) == data["methodCount"] > 0,
        "method count mismatch",
    )
    return dict(
        engine=data["engineVersion"],
        bundle=manifest["bundle_version"],
        methods=methods,
        aliases=[
            dict(id=a["method_id"], locator=a["artifact_locator_id"])
            for a in manifest.get("identity_aliases", [])
            if a["status"] == "verified"
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="*", type=Path)
    parser.add_argument(
        "--plan", type=Path, help="live delivery plan, paths relative to --root"
    )
    parser.add_argument("--root", type=Path)
    parser.add_argument(
        "--background",
        nargs="+",
        type=Path,
        help="comparable get-result LCIA JSON exports",
    )
    parser.add_argument(
        "--table", type=Path, help="create Markdown table without overwriting"
    )
    parser.add_argument(
        "--inventory",
        nargs="+",
        type=Path,
        help="optional matching get-result LCI files for --background",
    )
    parser.add_argument(
        "--methods",
        action="store_true",
        help="read checked installed method identities",
    )
    a = parser.parse_args()
    if (
        sum(map(bool, (a.runs, a.background, a.plan, a.methods))) != 1
        or bool(a.plan) != bool(a.root)
        or ((a.background or a.methods) and a.table)
        or (a.inventory and not a.background)
    ):
        parser.error(
            "choose --methods, Run directories, --root PROJECT --plan PLAN, or --background FILE ..."
        )
    failures = []
    results = {}
    try:
        if a.methods:
            print(json.dumps(installed_methods(), indent=2))
            return
        if a.background:
            print(
                json.dumps(
                    dict(ok=True, **background(a.background, a.inventory or [])),
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
            return
        if a.plan:
            entries = json.loads(a.plan.read_bytes(), object_pairs_hook=unique)[
                "expected_models"
            ]
            require(entries, "empty expected_models")
        else:
            entries = [dict(directory=str(path)) for path in a.runs]
        for entry in entries:
            key = entry["directory"]
            try:
                require(key not in results, "duplicate run")
                path = safe(a.root, key) if a.root else Path(key)
                ledger_raw = (
                    safe(a.root, entry["values"]).read_bytes()
                    if "values" in entry
                    else None
                )
                ledger = (
                    json.loads(ledger_raw, object_pairs_hook=unique)
                    if ledger_raw is not None
                    else None
                )
                require(
                    ledger_raw is None or isinstance(ledger, dict),
                    "invalid numerical ledger",
                )
                files = {}
                if ledger is not None:
                    files[entry["values"]] = sha256(ledger_raw).hexdigest()

                def load(name):
                    raw = safe(path, name).read_bytes()
                    files[name] = sha256(raw).hexdigest()
                    return raw

                layout = (
                    "native" if (path / "output/prepared.json").is_file() else "flat"
                )
                r = inspect(load, layout, ledger)
                r.update(
                    {
                        k: entry[k]
                        for k in ("product", "stage", "scenario", "assumptions")
                        if k in entry
                    }
                )
                r.update(
                    inputs=files,
                    checked=["binding", "equations", "links", "LCIA"]
                    + (["declarations"] if ledger is not None else []),
                    skipped=[] if ledger is not None else ["declarations"],
                )
                results[key] = r
            except (
                OSError,
                ValueError,
                TypeError,
                ArithmeticError,
                KeyError,
                IndexError,
                AttributeError,
            ) as ex:
                failures.append(dict(directory=key, error=str(ex)))
        if a.table and not failures:
            with a.table.open("x", encoding="utf-8") as f:
                f.write(table(results))
        print(
            json.dumps(
                dict(
                    ok=not failures,
                    checked=len(results),
                    expected=len(entries),
                    failures=failures,
                    cases=results,
                    **portfolio(results),
                ),
                ensure_ascii=False,
                allow_nan=False,
            )
        )
        if failures:
            sys.exit(1)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        ArithmeticError,
    ) as ex:
        parser.error(str(ex))


if __name__ == "__main__":
    main()
