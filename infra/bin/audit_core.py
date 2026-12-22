"""Shared parsing, method-metadata, graph, and numeric validation helpers for lca-check."""

from collections import defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess

from lca_checks import number, reference, require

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
    entries = (
        data
        if isinstance(data, list)
        else data.get("files")
        if isinstance(data, dict)
        else []
    )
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


def resolve_method_names(method_ids, *, installed_fn=None, cache=None):
    """Best-effort cached lookup of canonical method names for UUID axes only."""
    if not any(isinstance(mid, str) and _UUID_RE.fullmatch(mid) for mid in method_ids):
        return {}
    meta_cache = _METHOD_META_CACHE if cache is None else cache
    loader = installed_methods if installed_fn is None else installed_fn
    env_cache = os.environ.get("TIANGONG_LCA_STATIC_CACHE", "").strip()
    cache_key = env_cache or "__installed__"
    if cache_key not in meta_cache:
        names = {}
        try:
            if env_cache:
                methods, _ = _load_manifest_methods(env_cache)
            else:
                methods = loader()["methods"]
            for m in methods:
                if m.get("name"):
                    names[m["id"]] = m["name"]
        except Exception:
            names = {}
        meta_cache[cache_key] = names
    return meta_cache[cache_key]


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


def unique(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, f"duplicate JSON key {k}")
        out[k] = v
    return out


def port(p):
    return str(p["instanceId"]) + "/" + str(p["exchangeId"])


def flow_identity_key(inv_axis):
    """Stable identity key for an inventory axis: flow_id@version|direction|unit."""
    if isinstance(inv_axis, dict):
        flow = inv_axis.get("flow")
        if isinstance(flow, dict):
            fid = str(flow.get("id") or "")
            fver = str(flow.get("version") or "")
        else:
            fid = str(inv_axis.get("id") or inv_axis.get("flow") or "")
            fver = str(inv_axis.get("version") or "")
        direction = str(inv_axis.get("direction") or "")
        unit = str(inv_axis.get("unit") or "")
        ref = f"{fid}@{fver}" if fver else fid
        parts = [p for p in (ref, direction, unit) if p]
        if parts:
            return "|".join(parts)
    if isinstance(inv_axis, str):
        return inv_axis
    return json.dumps(inv_axis, sort_keys=True, ensure_ascii=False)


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
