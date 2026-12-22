"""Read native Runs or an explicit delivery plan. No discovery, execution or writes to projects."""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from lca_checks import number, reference, require
from production_release import safe

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_METHOD_META_CACHE = {}


def _norm_name(value):
    return " ".join(str(value).split()).casefold()


def _pick_lang_text(value, lang="en"):
    """Extract text for a preferred xml:lang from a TIDAS string, dict, or list."""
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, dict):
        text = value.get("#text")
        return text.strip() if isinstance(text, str) and text.strip() else None
    if isinstance(value, list):
        fallback = None
        for item in value:
            if isinstance(item, dict):
                t = item.get("#text")
                if isinstance(t, str) and t.strip():
                    if item.get("@xml:lang") == lang:
                        return t.strip()
                    if fallback is None:
                        fallback = t.strip()
            elif isinstance(item, str) and item.strip() and fallback is None:
                fallback = item.strip()
        return fallback
    return None


def _read_list_metadata(static_cache):
    """Read optional method name/unit metadata from static_cache/lciamethods/list.json."""
    by_file = {}
    by_id = {}
    if not static_cache:
        return by_file, by_id
    list_path = Path(static_cache) / "lciamethods/list.json"
    if not list_path.is_file() or list_path.is_symlink():
        return by_file, by_id
    try:
        data = json.loads(list_path.read_bytes())
    except (OSError, ValueError):
        return by_file, by_id
    entries = data if isinstance(data, list) else data.get("files") if isinstance(data, dict) else []
    for item in entries or []:
        if not isinstance(item, dict):
            continue
        desc = item.get("description")
        name_en = _pick_lang_text(desc, "en") or _pick_lang_text(item.get("name"), "en")
        name_zh = _pick_lang_text(desc, "zh")
        rq = item.get("referenceQuantity")
        unit = None
        if isinstance(rq, dict):
            unit = _pick_lang_text(rq.get("common:shortDescription"), "en")
        meta = {}
        if name_en:
            meta["name"] = name_en
        if name_zh:
            meta["name_zh"] = name_zh
        if unit:
            meta["unit"] = unit
        if not meta:
            continue
        fname = item.get("filename")
        if isinstance(fname, str) and fname:
            by_file[fname] = meta
        mid, mver = item.get("id"), item.get("version")
        if isinstance(mid, str) and mid and isinstance(mver, str) and mver:
            by_id[(mid, mver)] = meta
    return by_file, by_id


def _load_manifest_methods(static_cache):
    manifest_path = Path(static_cache) / "lciamethods/cache_manifest.json"
    require(not manifest_path.is_symlink(), f"Symlink rejected: {manifest_path}")
    manifest = json.loads(manifest_path.read_bytes())
    require(manifest["release_ready"] is True, "unverified method manifest")
    by_file, by_id = _read_list_metadata(static_cache)
    methods = []
    for m in manifest["methods"]:
        entry = dict(id=m["method_id"], version=m["method_version"])
        meta = (
            by_file.get(m.get("artifact_filename"))
            or by_id.get((m["method_id"], m["method_version"]))
            or by_id.get((m.get("artifact_locator_id"), m["method_version"]))
            or {}
        )
        for field in ("name", "name_zh", "unit"):
            if meta.get(field):
                entry[field] = meta[field]
        methods.append(entry)
    return methods, manifest


def _resolve_method_names(method_ids):
    """Best-effort cached lookup of canonical method names for UUID axes only."""
    if not any(isinstance(mid, str) and _UUID_RE.fullmatch(mid) for mid in method_ids):
        return {}
    env_cache = os.environ.get("TIANGONG_LCA_STATIC_CACHE", "").strip()
    cache_key = env_cache or "__installed__"
    if cache_key not in _METHOD_META_CACHE:
        names = {}
        try:
            if env_cache:
                methods, _ = _load_manifest_methods(env_cache)
            else:
                methods = installed_methods()["methods"]
            for m in methods:
                if m.get("name"):
                    names[m["id"]] = m["name"]
        except Exception:
            names = {}
        _METHOD_META_CACHE[cache_key] = names
    return _METHOD_META_CACHE[cache_key]


def _exchange_signature(exchanges):
    """Canonical SHA-256 of sorted process exchanges for identity collision detection."""
    rows = []
    for e in exchanges:
        flow_ref = reference(e["flow"])
        amt = e.get("amount")
        amt_key = None if amt is None else float(number(amt))
        rows.append([flow_ref, e.get("direction"), e.get("unit"), amt_key])
    rows.sort(key=lambda r: json.dumps(r, sort_keys=True, ensure_ascii=False))
    payload = json.dumps(rows, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return sha256(payload).hexdigest()

SKIP_DIRS = {".git", "__pycache__", "node_modules"}
TEXT_SUFFIXES = {
    ".txt",
    ".md",
    ".json",
    ".jsonl",
    ".csv",
    ".tsv",
    ".yaml",
    ".yml",
    ".toml",
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".sh",
    ".html",
    ".xml",
    ".ini",
    ".cfg",
    ".env",
    ".log",
}
LOCAL_PATH_RE = re.compile(
    r"(?:/Users/[A-Za-z0-9_.-]+/|/home/[A-Za-z0-9_.-]+/|[A-Za-z]:(?:\\\\|\\)Users(?:\\\\|\\)[A-Za-z0-9_.-]+(?:\\\\|\\))"
)
SECRET_PATTERNS = (
    ("api_key", re.compile(r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "private_key",
        re.compile(r"BEGIN (?:(?:RSA|EC|DSA|OPENSSH|PGP|ENCRYPTED) )?PRIVATE KEY"),
    ),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{16,})")),
)
CREDENTIAL_ASSIGN_RE = re.compile(
    r"""(?i)(?:^|[\s,{(\["'])([\w-]*(?:password|passwd|secret(?:_?(?:key|token))?|api_?(?:key|token)|access_?token|auth_?token|private_?key))["']?\s*[:=]\s*["']?([^\s,;}"'\]]{8,})"""
)
PLACEHOLDER_RE = re.compile(
    r"(?i)^(?:\[?redacted\]?|<[^>]+>|\*+|x+|your[_-].*|example.*|placeholder.*|changeme.*|dummy.*|sample.*|none|null|true|false|test[_-]?(?:only|placeholder))$"
)
RAW_SESSION_NAME_RE = re.compile(r"(?i)(?:rollout|transcript|session|events)")
RAW_SESSION_CONTENT_RE = re.compile(
    r'(?:"type"\s*:\s*"(?:session_meta|response_item|PLANNER_RESPONSE|USER_INPUT)"|"source"\s*:\s*"SYSTEM_INJECTED"|"thinking"\s*:|<SYSTEM_MESSAGE>|# AGENTS\.md instructions)'
)
OUTSIDE_SESSION_CONTENT_RE = re.compile(
    r'(?:"type"\s*:\s*"(?:session_meta|response_item|PLANNER_RESPONSE|USER_INPUT)"|"conversation_id"\s*:|"thread_id"\s*:|"tool_calls"\s*:|"thinking"\s*:)'
)
SYSTEM_BLOCK_RE = re.compile(
    r"(?:<SYSTEM_MESSAGE>.*?</SYSTEM_MESSAGE>|<environment_context>.*?</environment_context>|<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>)",
    re.DOTALL,
)
BARE_SYSTEM_TAG_RE = re.compile(
    r"</?(?:SYSTEM_MESSAGE|environment_context|ADDITIONAL_METADATA)>"
)
AGENTS_MD_MARKER_RE = re.compile(r"# AGENTS\.md instructions")
MAX_EXTENSIONLESS_TEXT_BYTES = 2 * 1024 * 1024
EXPORT_RESTRICTED_PREFIXES = (
    "evidence/",
    "notes/supplements/",
    "notes/",
    "self_eval/",
)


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


def inspect(load, layout, ledger=None, *, method_names=None):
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
    if method_names is None:
        method_names = _resolve_method_names([a["id"] for a in axes])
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
    sig_sets = defaultdict(set)
    for inst in m["instances"]:
        pid = reference(inst["process"])
        sig_sets[pid].add(_exchange_signature(inst["exchanges"]))
    process_signatures = {pid: sorted(sigs) for pid, sigs in sorted(sig_sets.items())}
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
        process_signatures=process_signatures,
        reference=n["reference"],
        demand=math.fsum(n["y"]),
        residuals=validate_numeric(n, calc),
        axes={},
    )
    if ledger is not None:
        require(isinstance(ledger, dict), "invalid numerical ledger")
        require(set(ledger) == set(values), "declared axis coverage")
    name_mismatches = []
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
        reported_name = (
            _pick_lang_text(axis.get("name"), "en")
            or _pick_lang_text(v.get("name"), "en")
        )
        canonical_name = (method_names or {}).get(mid)
        name = canonical_name or reported_name
        if (
            reported_name
            and canonical_name
            and _norm_name(reported_name) != _norm_name(canonical_name)
        ):
            name_mismatches.append(
                dict(
                    method=mid,
                    version=axis["version"],
                    unit=axis["unit"],
                    reported_name=reported_name,
                    canonical_name=canonical_name,
                )
            )
        item = dict(
            name=name,
            reported_name=reported_name,
            canonical_name=canonical_name,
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
        name_mismatches=name_mismatches,
    )
    return out


def portfolio(cases):
    users = defaultdict(set)
    attributes = defaultdict(dict)
    axis_cases = defaultdict(list)
    axis_meta = {}
    axis_zeros = defaultdict(lambda: {"no_factor": [], "no_active_inventory": [], "cancellation": []})
    sig_map = defaultdict(lambda: defaultdict(set))
    for key, r in cases.items():
        for pid in r["graph"]["processes"].values():
            users[pid].add(key)
        for pid, sigs in (r.get("process_signatures") or {}).items():
            items = [sigs] if isinstance(sigs, str) else list(sigs)
            for sig in items:
                sig_map[pid][sig].add(key)
        for name, value in r.get("assumptions", {}).items():
            attributes[name][key] = value
        for mid, ax in (r.get("axes") or {}).items():
            axis_cases[mid].append(key)
            if mid not in axis_meta:
                axis_meta[mid] = dict(name=ax.get("name"), unit=ax.get("unit"))
            elif not axis_meta[mid].get("name") and ax.get("name"):
                axis_meta[mid]["name"] = ax.get("name")
            reason = ax.get("zero")
            if reason:
                axis_zeros[mid].setdefault(reason, []).append(key)
    zero_axes_summary = {}
    for mid in sorted(axis_zeros):
        by_reason = {k: sorted(v) for k, v in axis_zeros[mid].items()}
        zero_count = sum(len(v) for v in by_reason.values())
        total = len(axis_cases[mid])
        if zero_count:
            zero_axes_summary[mid] = dict(
                name=axis_meta[mid].get("name"),
                unit=axis_meta[mid].get("unit"),
                total_cases=total,
                zero_cases=zero_count,
                by_reason=by_reason,
                all_zero=(zero_count == total),
            )
    identity_collisions = []
    for pid in sorted(sig_map):
        variants = sig_map[pid]
        if len(variants) >= 2:
            identity_collisions.append(
                dict(
                    process=pid,
                    variant_count=len(variants),
                    variants=[
                        dict(signature=sig, cases=sorted(cs))
                        for sig, cs in sorted(variants.items())
                    ],
                )
            )
    name_mismatches = []
    for key in sorted(cases):
        for mm in ((cases[key].get("review") or {}).get("name_mismatches") or []):
            name_mismatches.append(dict(case=key, **mm))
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
        zero_axes_summary=zero_axes_summary,
        identity_collisions=identity_collisions,
        name_mismatches=name_mismatches,
    )


def background(paths, inventory=(), *, method_names=None):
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
    group_names = {}
    name_mismatches = []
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
        impacts = data["data"]["impacts"]
        active_names = method_names
        if active_names is None:
            active_names = _resolve_method_names([hit["method"]["id"] for hit in impacts])
        for hit in impacts:
            m = hit["method"]
            key = reference(m)
            require(key not in scores, "duplicate impact")
            reported_name = (
                _pick_lang_text(m.get("name"), "en")
                or _pick_lang_text(m.get("description"), "en")
            )
            canonical_name = (active_names or {}).get(m["id"])
            name = canonical_name or reported_name
            if (
                reported_name
                and canonical_name
                and _norm_name(reported_name) != _norm_name(canonical_name)
            ):
                name_mismatches.append(
                    dict(
                        process=src,
                        method=m["id"],
                        version=m["version"],
                        unit=m["unit"],
                        reported_name=reported_name,
                        canonical_name=canonical_name,
                    )
                )
            value = number(hit["amount"]) / amount
            scores[key] = dict(
                name=name,
                reported_name=reported_name,
                canonical_name=canonical_name,
                value=value,
                unit=m["unit"],
            )
            gkey = (key, m["unit"], unit, ref.get("direction"))
            groups[gkey].append((src, value))
            if name and gkey not in group_names:
                group_names[gkey] = name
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
                name=group_names.get((method, impact, unit, direction)),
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
        name_mismatches=name_mismatches,
        scope="LCIA exports, check equivalence and inventory independently",
    )


def table(cases):
    lines = [
        "| Product | Stage | Scenario | Case | Method | Name | Version | Unit | Native | Adjustment | Declared |",
        "|---|---|---|---|---|---|---|---|---:|---:|---:|",
    ]
    for key, r in cases.items():
        for mid, a in r["axes"].items():
            fields = [r.get(k, "") for k in ("product", "stage", "scenario")] + [
                key,
                mid,
                a.get("name") or "",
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
    methods, manifest = _load_manifest_methods(data["staticCache"])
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


def _is_placeholder(val):
    return bool(PLACEHOLDER_RE.fullmatch(val.strip()))


def sanitize_text(text, *, max_len=None):
    """Strip system prompt blocks, local user paths, and credential patterns."""
    if not isinstance(text, str):
        return ""
    cleaned = SYSTEM_BLOCK_RE.sub("", text)
    cleaned = BARE_SYSTEM_TAG_RE.sub("[redacted]", cleaned)
    if cleaned.lstrip().startswith("# AGENTS.md instructions"):
        cleaned = "[system-instructions-removed]"
    else:
        cleaned = AGENTS_MD_MARKER_RE.sub("[system-instructions-removed]", cleaned)
    cleaned = LOCAL_PATH_RE.sub("<local-path>/", cleaned)
    for _, pat in SECRET_PATTERNS:
        cleaned = pat.sub("[redacted]", cleaned)

    def _redact_assign(m):
        val = m.group(2)
        if _is_placeholder(val):
            return m.group(0)
        return m.group(0).replace(val, "[redacted]")

    cleaned = CREDENTIAL_ASSIGN_RE.sub(_redact_assign, cleaned)
    if max_len is not None and len(cleaned) > max_len:
        cleaned = cleaned[:max_len] + "... [truncated]"
    return cleaned


def _load_restricted_sources(registry_path):
    restricted_paths = set()
    restricted_shas = set()
    if registry_path is None:
        return restricted_paths, restricted_shas
    reg = Path(registry_path)
    require(not reg.is_symlink(), f"symlink in registry path: {reg}")
    require(reg.is_file(), f"registry not found: {reg}")
    data = json.loads(reg.read_bytes(), object_pairs_hook=unique)
    require(
        isinstance(data, dict) and isinstance(data.get("sources"), list),
        "invalid evidence-registry format",
    )
    for entry in data["sources"]:
        if not isinstance(entry, dict):
            continue
        allowed = entry.get("external_upload_allowed")
        if allowed is None and isinstance(entry.get("rights"), dict):
            allowed = entry["rights"].get("external_upload_allowed")
        if allowed is False:
            raw_path = entry.get("path") or entry.get("relpath") or ""
            if isinstance(raw_path, str) and raw_path.strip():
                norm = Path(raw_path.strip()).as_posix().lstrip("./")
                restricted_paths.add(norm)
            digest_val = entry.get("sha256")
            if isinstance(digest_val, str) and re.fullmatch(
                r"[0-9a-fA-F]{64}", digest_val.strip()
            ):
                restricted_shas.add(digest_val.strip().lower())
    return restricted_paths, restricted_shas


def _restricted_path_candidates(rel):
    norm = Path(rel).as_posix().lstrip("./")
    candidates = {norm}
    for prefix in EXPORT_RESTRICTED_PREFIXES:
        if norm.startswith(prefix):
            stripped = norm.removeprefix(prefix).lstrip("./")
            if stripped:
                candidates.add(stripped)
    return candidates


def hygiene_scan(root_dir, *, registry_path=None):
    """Scan a directory tree for local paths, secrets, symlinks, restricted sources, and raw .jsonl dumps."""
    root = Path(root_dir)
    require(not root.is_symlink(), f"symlink not allowed: {root}")
    require(root.is_dir(), f"not a directory: {root}")
    restricted_paths, restricted_shas = _load_restricted_sources(registry_path)
    violations = []
    checked_files = 0
    stack = [root]
    while stack:
        current = stack.pop()
        entries = sorted(current.iterdir(), key=lambda p: p.name)
        for entry in entries:
            rel = entry.relative_to(root).as_posix()
            if entry.is_symlink():
                violations.append(
                    dict(path=rel, code="symlink", detail="symlink rejected")
                )
                continue
            if entry.is_dir():
                if entry.name in SKIP_DIRS:
                    continue
                stack.append(entry)
                continue
            if not entry.is_file():
                continue
            checked_files += 1
            raw_bytes = entry.read_bytes()
            # 1. Check restricted sources from evidence-registry.json
            matched_restricted = (
                bool(_restricted_path_candidates(rel) & restricted_paths)
                or (
                    bool(restricted_shas)
                    and sha256(raw_bytes).hexdigest() in restricted_shas
                )
            )
            if matched_restricted:
                violations.append(
                    dict(
                        path=rel,
                        code="restricted_source",
                        detail="file marked external_upload_allowed=false in evidence-registry",
                    )
                )
            # 2. Text / JSONL content checks
            is_jsonl = entry.suffix.lower() == ".jsonl"
            is_extensionless_text = (
                entry.suffix == ""
                and len(raw_bytes) <= MAX_EXTENSIONLESS_TEXT_BYTES
                and b"\x00" not in raw_bytes[:4096]
            )
            is_text = (
                entry.suffix.lower() in TEXT_SUFFIXES
                or entry.name.startswith(".env")
                or is_extensionless_text
            )
            if not (is_text or is_jsonl):
                continue
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                text = raw_bytes.decode("utf-8", errors="replace")
            if LOCAL_PATH_RE.search(text):
                violations.append(
                    dict(
                        path=rel,
                        code="local_path",
                        detail="contains local absolute user path",
                    )
                )
            secret_found = False
            for kind, pat in SECRET_PATTERNS:
                m = pat.search(text)
                if m:
                    if kind == "bearer_token" and _is_placeholder(m.group(1)):
                        continue
                    violations.append(
                        dict(
                            path=rel,
                            code="secret",
                            detail=f"matched credential pattern ({kind})",
                        )
                    )
                    secret_found = True
                    break
            if not secret_found:
                for m in CREDENTIAL_ASSIGN_RE.finditer(text):
                    if not _is_placeholder(m.group(2)):
                        violations.append(
                            dict(
                                path=rel,
                                code="secret",
                                detail=f"matched credential assignment ({m.group(1)})",
                            )
                        )
                        break
            if is_jsonl:
                parts = Path(rel).parts
                in_history = len(parts) >= 2 and parts[0] == "history"
                if not in_history:
                    if RAW_SESSION_NAME_RE.search(entry.name) or OUTSIDE_SESSION_CONTENT_RE.search(text):
                        violations.append(
                            dict(
                                path=rel,
                                code="unsanitized_jsonl",
                                detail="raw session .jsonl placed outside history/",
                            )
                        )
                elif RAW_SESSION_CONTENT_RE.search(text):
                    violations.append(
                        dict(
                            path=rel,
                            code="unsanitized_jsonl",
                            detail="unsanitized raw session content inside history/",
                        )
                    )
    violations.sort(key=lambda v: (v["path"], v["code"]))
    return dict(
        ok=not violations,
        checked_files=checked_files,
        violations=violations,
    )


def check_materiality(cases, *, evidence_meta=None, threshold=0.05):
    """Flag material (>= threshold) E4/E5 contributors missing Round-2 check and unmapped cutoffs."""
    thr = number(threshold)
    require(0 < thr <= 1, "threshold must be in (0, 1]")
    meta_map = evidence_meta or {}
    require(isinstance(meta_map, dict), "invalid evidence_meta")
    if (
        isinstance(meta_map.get("processes"), dict)
        and not any(
            isinstance(v, dict) and "evidence_level" in v
            for k, v in meta_map.items()
            if k != "processes"
        )
    ):
        meta_map = meta_map["processes"]

    def _lookup(case_key, pid):
        for candidate in (
            f"{case_key}:{pid}",
            pid,
            pid.split("@", 1)[0] if "@" in pid else None,
        ):
            if candidate and isinstance(meta_map.get(candidate), dict):
                return meta_map[candidate]
        return None

    material_contributors = []
    gaps = []
    for case_key, case_data in sorted(cases.items()):
        for mid, axis in sorted(case_data.get("axes", {}).items()):
            ranked = axis.get("processes") or []
            gross = math.fsum(abs(v) for _, v in ranked)
            for pid, val in ranked:
                share = abs(val) / gross if gross else 0.0
                if share < thr:
                    continue
                item = dict(
                    case=case_key,
                    axis=mid,
                    process=pid,
                    share=share,
                    value=val,
                )
                meta = _lookup(case_key, pid)
                if meta is not None:
                    level = str(meta.get("evidence_level") or "").strip().upper()
                    raw_r2 = meta.get("round2_checked", False)
                    require(
                        isinstance(raw_r2, bool),
                        f"round2_checked must be a boolean for {pid}",
                    )
                    r2 = raw_r2 is True
                    item.update(
                        evidence_level=level or None,
                        round2_checked=r2,
                        root_cause=meta.get("root_cause"),
                    )
                    if level in ("E4", "E5") and not r2:
                        gaps.append(
                            dict(
                                case=case_key,
                                axis=mid,
                                process=pid,
                                share=share,
                                evidence_level=level,
                                round2_checked=False,
                                root_cause=meta.get("root_cause"),
                                code="round2_remediation_required",
                                detail=(
                                    f"material contributor ({share:.1%} >= {thr:.0%}) "
                                    f"has {level} provenance without Round-2 remediation"
                                ),
                            )
                        )
                material_contributors.append(item)
        unmapped = (case_data.get("review") or {}).get("unmapped_cutoffs") or {}
        for mid, ports in sorted(unmapped.items()):
            if ports:
                gaps.append(
                    dict(
                        case=case_key,
                        axis=mid,
                        ports=list(ports),
                        code="unmapped_cutoffs",
                        detail=f"axis {mid} has {len(ports)} unmapped cutoff port(s)",
                    )
                )
    return dict(
        ok=not gaps,
        advisory=True,
        threshold=thr,
        material_contributors=material_contributors,
        gaps=gaps,
    )


def write_self_eval(target, payload):
    """Atomically write self-check payload strictly inside a self_eval/ directory (mode 0700)."""
    path = Path(target)
    require(not path.is_symlink(), f"symlink not allowed: {path}")
    if "self_eval" in path.parts:
        idx = path.parts.index("self_eval")
        se_dir = Path(*path.parts[: idx + 1])
        dest = path / "self_check.json" if path == se_dir else path
    else:
        if path.suffix:
            se_dir = path.parent / "self_eval"
            dest = se_dir / path.name
        else:
            se_dir = path / "self_eval"
            dest = se_dir / "self_check.json"
    require(not se_dir.is_symlink(), f"symlink self_eval dir: {se_dir}")
    se_dir.parent.mkdir(parents=True, exist_ok=True)
    se_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(se_dir, 0o700)
    cur = se_dir
    for part in dest.relative_to(se_dir).parts[:-1]:
        cur = cur / part
        require(not cur.is_symlink(), f"symlink in self_eval path: {cur}")
        cur.mkdir(mode=0o700, exist_ok=True)
    require(not dest.is_symlink(), f"symlink self_eval output: {dest}")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=dest.parent, delete=False
        ) as f:
            tmp_path = Path(f.name)
            json.dump(payload, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return dest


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
    parser.add_argument(
        "--hygiene",
        type=Path,
        help="scan directory for local paths, secrets, symlinks, restricted sources, and raw .jsonl",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        help="optional evidence-registry.json for --hygiene",
    )
    parser.add_argument(
        "--materiality",
        action="store_true",
        help="run materiality Round-2 remediation and cutoff check on inspected cases",
    )
    parser.add_argument(
        "--evidence-meta",
        type=Path,
        help="optional process/flow evidence metadata JSON for --materiality",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.05,
        help="materiality share threshold for --materiality (default 0.05)",
    )
    parser.add_argument(
        "--require-methods",
        nargs="+",
        help="verify these method IDs (or id@version) are present in outputs",
    )
    parser.add_argument(
        "--self-eval-out",
        type=Path,
        help="atomically write self-check JSON inside a self_eval/ directory (mode 0700)",
    )
    a = parser.parse_args()
    if (
        sum(map(bool, (a.runs, a.background, a.plan, a.methods, a.hygiene))) != 1
        or bool(a.plan) != bool(a.root)
        or ((a.background or a.methods or a.hygiene) and a.table)
        or (a.inventory and not a.background)
        or (a.registry and not a.hygiene)
        or ((a.materiality or a.evidence_meta) and not (a.runs or a.plan))
        or (a.require_methods and not (a.runs or a.plan or a.background))
    ):
        parser.error(
            "choose --methods, --hygiene DIR, Run directories, --root PROJECT --plan PLAN, or --background FILE ..."
        )
    failures = []
    results = {}
    try:
        if a.methods:
            out_obj = installed_methods()
            if a.self_eval_out:
                write_self_eval(a.self_eval_out, out_obj)
            print(json.dumps(out_obj, ensure_ascii=False, indent=2))
            return
        if a.hygiene:
            scan = hygiene_scan(a.hygiene, registry_path=a.registry)
            if a.self_eval_out:
                write_self_eval(a.self_eval_out, scan)
            print(json.dumps(scan, ensure_ascii=False, allow_nan=False))
            if not scan["ok"]:
                sys.exit(1)
            return
        if a.background:
            bg = background(a.background, a.inventory or [])
            missing_req = {}
            if a.require_methods:
                for row in bg["backgrounds"]:
                    present_refs = set(row["impacts_per_unit"])
                    present_ids = {ref.split("@", 1)[0] for ref in present_refs}
                    miss = [
                        req
                        for req in a.require_methods
                        if (req not in present_refs if "@" in req else req not in present_ids)
                    ]
                    if miss:
                        missing_req[row["process"]] = miss
            bg_ok = not missing_req
            out_obj = dict(ok=bg_ok, **bg)
            if a.require_methods:
                out_obj["missing_requested_axes"] = missing_req
            if a.self_eval_out:
                write_self_eval(a.self_eval_out, out_obj)
            print(
                json.dumps(
                    out_obj,
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
            if not bg_ok:
                sys.exit(1)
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
        materiality_report = None
        if a.materiality:
            ev_meta = None
            if a.evidence_meta:
                require(
                    not a.evidence_meta.is_symlink(),
                    f"symlink in evidence-meta: {a.evidence_meta}",
                )
                ev_meta = json.loads(
                    a.evidence_meta.read_bytes(), object_pairs_hook=unique
                )
            materiality_report = check_materiality(
                results, evidence_meta=ev_meta, threshold=a.threshold
            )
        missing_req = {}
        if a.require_methods:
            for key, r in sorted(results.items()):
                axes = r.get("axes") or {}
                present_refs = {f"{mid}@{ax['version']}" for mid, ax in axes.items()}
                present_ids = set(axes)
                miss = [
                    req
                    for req in a.require_methods
                    if (req not in present_refs if "@" in req else req not in present_ids)
                ]
                if miss:
                    missing_req[key] = miss
        overall_ok = (not failures) and (not missing_req)
        payload = dict(
            ok=overall_ok,
            checked=len(results),
            expected=len(entries),
            failures=failures,
            cases=results,
            **portfolio(results),
        )
        if a.require_methods:
            payload["missing_requested_axes"] = missing_req
        if materiality_report is not None:
            payload["materiality"] = materiality_report
        if a.self_eval_out:
            write_self_eval(a.self_eval_out, payload)
        print(
            json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
            )
        )
        if not overall_ok:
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
