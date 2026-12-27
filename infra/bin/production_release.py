"""Seal a selection of native checkpoints without changing any production task."""

import argparse
from hashlib import sha256
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from project import _open_questions_lines, child, project, read, shared_fact_list, write


def sha256_file(path):
    digest_obj = sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(65536):
            digest_obj.update(chunk)
    return digest_obj.hexdigest()


def check(value, msg):
    if not value:
        raise ValueError(msg)


def safe(root, rel):
    check(
        rel
        and not Path(rel).is_absolute()
        and str(Path(rel)) == rel
        and ".." not in Path(rel).parts,
        "unsafe path",
    )
    for part in Path(rel).parts:
        root = root / part
        check(not root.is_symlink(), "symlink in release path")
    return root


def digest(path):
    return sha256_file(path)


def snapshot(p, label):
    path = child(p / "trajectory", label) / "manifest.json"
    check(not path.is_symlink(), "linked manifest")
    m = read(path)
    check(m["label"] == label, "wrong checkpoint")
    return path, m


def inventory(p):
    seen = {}
    snapshots = {}
    for path in sorted(safe(p, "trajectory").glob("*/manifest.json")):
        label = path.parent.name
        _, m = snapshot(p, label)
        snapshots[label] = dict(
            tasks=m["tasks"],
            sha256=digest(path),
            role=m.get("role"),
            parent=m.get("related_to"),
            events=m["count"],
        )
        for task in m["tasks"]:
            seen.setdefault(task, []).append(label)
    tasks = {
        d.name
        for d in safe(p, "runs").iterdir()
        if d.is_dir() and not d.name.startswith(".")
    }
    return dict(
        tasks={k: seen.get(k, []) for k in sorted(tasks | set(seen))},
        unarchived=sorted(tasks - set(seen)),
        checkpoints=snapshots,
    )


def aliases(names):
    check(
        isinstance(names, list)
        and all(
            isinstance(name, str)
            and name.strip()
            and len(name) <= 120
            and not any(c in name for c in "/\\\n\r")
            for name in names
        ),
        "aliases must be a list of company names",
    )
    return sorted(set(name.strip() for name in names))


def model_gaps(plan, models):
    """Absence is measured against the order, even with no model files."""
    declared = plan.get("expected_models", [])
    expected, warnings = set(), []
    products = {p["id"] for p in plan["products"]}
    folders = {(x["label"], x["directory"]): x for x in models}
    for item in declared:
        product, path = item["product"], item["directory"]
        key = item["label"], path
        check(
            product in products and key not in expected and item["stage"].strip(),
            "invalid expected model",
        )
        parts = Path(path).parts
        check(
            len(parts) >= 4
            and ".." not in parts
            and parts[0] == "runs"
            and parts[2] == "work"
            and Path(path).as_posix() == path,
            "expected model path",
        )
        task = plan["tasks"][parts[1]]
        check(
            task["role"] == "active"
            and task["label"] == key[0]
            and product in task["products"],
            "model owner",
        )
        expected.add(key)
        if key not in folders:
            warnings.append(
                dict(
                    product=product,
                    stage=item["stage"],
                    label=key[0],
                    directory=path,
                    missing=["model_directory_or_prepared"],
                )
            )
    for product in sorted(products - {q["product"] for q in declared}):
        candidates = [
            m for m in models if product in m["products"] and not m["missing"]
        ]
        if not any(len(m["products"]) == 1 for m in candidates):
            warnings.append(
                dict(
                    product=product,
                    missing=["product_mapping" if candidates else "native_model"],
                )
            )
    return warnings


def check_delivery(p, plan, models, files, manifests, warnings, live):
    # Check exactly the selected bytes, never import a delivered program.
    from production_audit import inspect, table, unique

    release = plan["release"]
    check(
        release["project"] == p.name
        and release["owner"].strip()
        and release["version"].strip(),
        "release project/owner/version",
    )
    actual = {(m["label"], m["directory"]): m for m in models}
    entries = plan.get("expected_models", [])
    check(
        entries or release.get("limitations", "").strip(),
        "list expected models or declare no numerical delivery",
    )
    declared = {(x["label"], x["directory"]) for x in entries}
    results = {}
    seen = set()
    for key in sorted(actual.keys() - declared):
        warnings.append(dict(directory=key[1], missing=["case_assignment"]))
    for row in entries:
        label, directory = row["label"], row["directory"]
        model = actual.get((label, directory))
        check(
            row["role"]
            in (
                "baseline",
                "alternative",
                "sensitivity",
                "revision",
                "proxy",
                "component",
            )
            and row["scenario"].strip(),
            "case role/scenario",
        )
        check(
            all(
                re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,89}", key)
                for key in row.get("assumptions", {})
            ),
            "use short assumption IDs",
        )
        for dep in row.get("dependencies", []):
            lab, path = dep["label"], dep["path"]
            check(
                path.startswith("runs/") and "/work/" in path and lab in manifests,
                "dependency scope",
            )
            safe(p, path)
            fingerprint = manifests[lab]["files"][path]
            check(
                re.fullmatch("[a-f0-9]{64}", fingerprint)
                and digest(safe(p, "trajectory/_files/" + fingerprint)) == fingerprint,
                "dependency changed",
            )
            if live and not dep.get("historical_basis"):
                check(
                    digest(safe(p, path)) == fingerprint, "changed dependency " + path
                )
        if not model or model["missing"]:
            continue

        def blob(path):
            return safe(p, "trajectory/_files/" + files[label][path]).read_bytes()

        ledger = None
        if "values" in row:
            path = row["values"]
            check(
                path.startswith("runs/")
                and "/work/" in path
                and path.endswith(".json")
                and (label, path) not in seen,
                "unique values file per case",
            )
            seen.add((label, path))
            ledger = json.loads(blob(path), object_pairs_hook=unique)
            check(isinstance(ledger, dict), "invalid values document")
        elif row["role"] != "component":
            warnings.append(dict(directory=directory, missing=["declared_values"]))
        out = inspect(
            lambda name: blob(directory + "/" + name), model["layout"], ledger
        )
        out.update({k: row[k] for k in ("stage", "product", "scenario")})
        check(directory not in results, "duplicate report directory")
        results[directory] = {k: out[k] for k in ("product", "stage", "scenario")}
        results[directory]["axes"] = {
            k: {
                key: value
                for key, value in v.items()
                if key in ("name", "version", "unit", "native", "terms", "declared")
            }
            for k, v in out["axes"].items()
        }
    if release.get("table"):
        ref = release["table"]
        raw = safe(
            p, "trajectory/_files/" + files[ref["label"]][ref["path"]]
        ).read_bytes()
        check(
            raw.decode() == table(results),
            "result table differs from frozen calculations",
        )
    if not live:
        check(
            not warnings or release.get("limitations", "").strip(),
            "unexplained delivery gaps",
        )


def assemble(p, plan, *, live=True):
    aliases(plan.get("aliases", []))
    check(not p.is_symlink() and not (p / "trajectory").is_symlink(), "linked project")
    inv = inventory(p) if live else None
    tasks = plan["tasks"]
    if live:
        check(
            set(tasks) == set(inv["tasks"]),
            "classify every task including unarchived tasks",
        )
    products = [r["id"] for r in plan["products"]]
    check(
        products and len(products) == len(set(products)) and all(products),
        "duplicate or missing products",
    )
    check(plan["scope"].strip() and tasks, "delivery scope")
    labels = set(plan["timeline"]) | set(plan.get("materials", []))
    active = set()
    for t, r in tasks.items():
        child(p / "runs", t)
        check(
            r["role"] in ("active", "history", "excluded") and r["reason"].strip(),
            t + " role and reason",
        )
        if r["role"] == "excluded":
            continue
        labels.add(r["label"])
        if r["role"] == "active":
            check(
                r["products"] and set(r["products"]) <= set(products),
                t + " product scope",
            )
            active.add(t)
    check(
        active and {k for t in active for k in tasks[t]["products"]} == set(products),
        "unassigned delivery",
    )
    for t in active:
        check(set(tasks[t]["depends_on"]) <= active, t + " inactive dependency")
    manifests = {}
    lock = {}
    sessions = {}
    for label in sorted(labels):
        path, m = snapshot(p, label)
        check(
            digest(safe(path.parent, "events.jsonl")) == m["events_sha256"],
            "event mismatch",
        )
        lock[label] = digest(path)
        manifests[label] = m
        sessions[label] = {
            k: m.get(k)
            for k in (
                "host",
                "session",
                "created",
                "coverage",
                "related_to",
                "role",
                "since",
                "tasks",
            )
        }
        sessions[label]["children"] = [
            dict(session=c["session"], task=c["task"]) for c in m["children"]
        ]
    files = {}
    models = []
    warnings = []

    def add(label, name):
        value = manifests[label]["files"][name]
        check(re.fullmatch("[a-f0-9]{64}", value), "invalid digest")
        raw = safe(p, "trajectory/_files/" + value)
        check(digest(raw) == value, "changed evidence " + name)
        files.setdefault(label, {})[name] = value

    for t, r in tasks.items():
        if r["role"] == "excluded":
            continue
        label = r["label"]
        m = manifests[label]
        check(t in m["tasks"], t + " missing in selected checkpoint")
        if r["role"] != "active":
            continue
        prefix = "runs/" + t + "/"
        names = [f for f in m["files"] if f.startswith(prefix)]
        check(names, t + " empty checkpoint")
        for name in names:
            add(label, name)
            if name.endswith("/prepared.json") and "/work/" in name:
                root = name.removesuffix("/prepared.json")
                standard = root.endswith("/output")
                directory = root.removesuffix("/output") if standard else root
                lcia = directory + ("/calc_lcia.json" if standard else "/lcia_25.json")
                missing = [k for k in [root + "/result.json", lcia] if k not in names]
                if missing:
                    warnings.append(dict(directory=directory, missing=missing))
                models.append(
                    dict(
                        task=t,
                        label=label,
                        products=r["products"],
                        directory=directory,
                        layout="native" if standard else "flat",
                        missing=missing,
                    )
                )
        if live:
            for name in safe(p, "runs/" + t + "/work").rglob("*"):
                check(not name.is_symlink(), "linked work file")
                if (
                    name.is_file()
                    and name.suffix.lower()
                    in (
                        ".json",
                        ".csv",
                        ".pdf",
                        ".xlsx",
                        ".md",
                        ".txt",
                        ".py",
                        ".js",
                        ".mjs",
                        ".sh",
                        ".ts",
                        ".yaml",
                        ".toml",
                    )
                    and not any(
                        part.startswith(".") for part in name.relative_to(p).parts
                    )
                ):
                    rel = name.relative_to(p).as_posix()
                    if m["files"].get(rel) != digest(name):
                        check(
                            r.get("historical_basis"),
                            "new or changed working file, capture or justify historical version: "
                            + rel,
                        )
    for label in plan.get("materials", []):
        for name in manifests[label]["files"]:
            if name.startswith("enterprise/sources/"):
                add(label, name)
    # Keep historical seals reproducible. All new seals carry this key.
    if live or "expected_models" in plan:
        warnings.extend(model_gaps(plan, models))
    if "release" in plan:
        check_delivery(p, plan, models, files, manifests, warnings, live)
    supplement = {}
    for f in plan.get("supplements", []):
        check(
            Path(f).name == f
            and not f.startswith(".")
            and f.endswith((".md", ".json", ".html"))
            and not re.search("auth|secret|session|token|cookie|credential", f, re.I),
            "unsafe supplement",
        )
        if live:
            supplement[f] = digest(safe(p, f))
        else:
            supplement[f] = plan["sealed_supplements"][f]
    check(plan.get("timeline") or plan.get("timeline_limitation"), "declare trace gaps")
    if live and plan.get("timeline"):
        tl_labels = list(plan["timeline"])
        raw_tl_lim = plan.get("timeline_limitation")
        tl_lim = raw_tl_lim.strip() if isinstance(raw_tl_lim, str) else ""
        has_handoff_only = any(
            manifests[tl].get("coverage") == "handoff-only" for tl in tl_labels
        )
        all_zero_events = all(manifests[tl].get("count", 0) == 0 for tl in tl_labels)
        if (has_handoff_only or all_zero_events) and not tl_lim:
            raise ValueError(
                "declare timeline_limitation for handoff-only or 0-event timeline snapshots (or recapture with --thread)"
            )
    check(
        not any(
            x.get("role") in ("digest", "critique", "review")
            for k, x in sessions.items()
            if k in plan["timeline"]
        ),
        "isolate historic opinions",
    )
    return dict(
        schema="lca-release/1",
        plan={**plan, "sealed_supplements": supplement},
        lock=lock,
        models=models,
        files=files,
        sessions=sessions,
        warnings=warnings,
    )


ENTERPRISE_EXPORT_FILES = (
    "enterprise/products.csv",
    "enterprise/overview.md",
    "enterprise/db-candidates.md",
    "enterprise/shared-facts.json",
    "enterprise/evidence-registry.json",
)
_TIDAS_ROOT_INFO = {
    "processDataSet": ("process", "processInformation"),
    "flowDataSet": ("flow", "flowInformation"),
    "sourceDataSet": ("source", "sourceInformation"),
    "contactDataSet": ("contact", "contactInformation"),
    "lifeCycleModelDataSet": ("model", "lifeCycleModelInformation"),
}
_CLAIM_PATH_SUFFIX_RE = re.compile(
    r"(?i)\.(?:json|md|csv|tsv|pdf|xlsx|xls|txt|html|htm|py|xml|yaml|yml)$"
)


def _tidas_identity_and_digest(raw_bytes):
    try:
        doc = json.loads(raw_bytes)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict):
        return None
    for root_key, (kind, info_key) in _TIDAS_ROOT_INFO.items():
        body = doc.get(root_key)
        if not isinstance(body, dict):
            continue
        info = body.get(info_key)
        admin = body.get("administrativeInformation")
        if not isinstance(info, dict) or not isinstance(admin, dict):
            continue
        dsi = info.get("dataSetInformation")
        pub = admin.get("publicationAndOwnership")
        if not isinstance(dsi, dict) or not isinstance(pub, dict):
            continue
        uid = dsi.get("common:UUID")
        ver = pub.get("common:dataSetVersion")
        if isinstance(uid, str) and uid.strip() and isinstance(ver, str) and ver.strip():
            canon = json.dumps(
                body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
            return (kind, uid.strip().lower(), ver.strip()), sha256(canon).hexdigest()
    return None


def _collect_tidas_conflicts(entries):
    seen = {}
    for rel, raw_bytes in entries:
        ident = _tidas_identity_and_digest(raw_bytes)
        if ident is None:
            continue
        key, canon_sha = ident
        seen.setdefault(key, {}).setdefault(canon_sha, []).append(rel)
    conflicts = []
    for (kind, uid, ver), variants in sorted(seen.items()):
        if len(variants) > 1:
            conflicts.append(
                dict(
                    kind=kind,
                    id=f"{uid}@{ver}",
                    variants=[paths[0] for paths in variants.values()],
                )
            )
    return conflicts


def _find_tidas_conflicts_in_dir(root_dir):
    root = Path(root_dir)
    if not root.is_dir():
        return []
    entries = (
        (path.relative_to(root).as_posix(), path.read_bytes())
        for path in sorted(root.rglob("*.json"))
        if not path.is_symlink() and path.is_file()
    )
    return _collect_tidas_conflicts(entries)


_BARE_WORK_MODEL_FILES = {
    "prepared.json",
    "result.json",
    "calc_lcia.json",
    "lcia_25.json",
    "lcia.json",
    "values.json",
    "contributions.json",
    "prepare_request.json",
}


def _collect_model_file_sets(obj, plan, *, include_unassigned=False):
    """Partition archived model files into active exported triplets vs suppressed unassigned dirs."""
    expected_map = {
        (row["label"], row["directory"]): row
        for row in plan.get("expected_models", [])
        if isinstance(row, dict) and row.get("label") and row.get("directory")
    }
    has_explicit_expected = bool(expected_map)
    expected_dirs_by_label = {}
    expected_claimed_files = set()
    for row in plan.get("expected_models", []):
        if not isinstance(row, dict) or not row.get("label") or not row.get("directory"):
            continue
        rlbl = row["label"]
        expected_dirs_by_label.setdefault(rlbl, set()).add(row["directory"].rstrip("/"))
        if row.get("values"):
            expected_claimed_files.add((rlbl, row["values"]))
        for dep in row.get("dependencies", []):
            if isinstance(dep, dict) and dep.get("label") and dep.get("path"):
                expected_claimed_files.add((dep["label"], dep["path"]))

    suppressed_files = set()
    exported_triplets = set()
    exported_model_dirs = set()
    for m in obj.get("models", []):
        label = m["label"]
        directory = m["directory"]
        layout = m["layout"]
        row = expected_map.get((label, directory))
        if has_explicit_expected and row is None and not include_unassigned:
            dir_norm = directory.rstrip("/")
            prefix = dir_norm + "/"
            parts = Path(dir_norm).parts
            exp_dirs = expected_dirs_by_label.get(label, set())
            is_ancestor = any(ed == dir_norm or ed.startswith(prefix) for ed in exp_dirs)
            label_files = obj.get("files", {}).get(label, {})
            if len(parts) >= 4 and not is_ancestor:
                for rel in label_files:
                    if rel.startswith(prefix) and (label, rel) not in expected_claimed_files:
                        suppressed_files.add((label, rel))
            else:
                out_prefix = prefix + "output/"
                for rel in label_files:
                    if (label, rel) in expected_claimed_files:
                        continue
                    if rel.startswith(out_prefix):
                        suppressed_files.add((label, rel))
                    elif rel.startswith(prefix):
                        tail = rel[len(prefix):]
                        if "/" not in tail and tail in _BARE_WORK_MODEL_FILES:
                            suppressed_files.add((label, rel))
            continue
        if m.get("missing"):
            continue
        exported_model_dirs.add(_strip_dot_slash(directory))
        if layout == "native":
            triplets = (
                directory + "/output/prepared.json",
                directory + "/output/result.json",
                directory + "/calc_lcia.json",
            )
        else:
            triplets = (
                directory + "/prepared.json",
                directory + "/result.json",
                directory + "/lcia_25.json",
            )
        for rel in triplets:
            exported_triplets.add((label, rel))
        if row and row.get("values"):
            exported_triplets.add((label, row["values"]))
    return expected_map, suppressed_files, exported_triplets, exported_model_dirs


def _strip_dot_slash(raw):
    s = str(raw).strip()
    while s.startswith("./"):
        s = s[2:]
    return s.rstrip("/")


def _sanitize_json_strings(value, sanitize_fn):
    if isinstance(value, str):
        return sanitize_fn(value)
    if isinstance(value, list):
        return [_sanitize_json_strings(v, sanitize_fn) for v in value]
    if isinstance(value, dict):
        return {
            (sanitize_fn(k) if isinstance(k, str) else k): _sanitize_json_strings(v, sanitize_fn)
            for k, v in value.items()
        }
    return value


_EXTERNAL_REF_RE = re.compile(
    r"(?i)^(?:https?://|mailto:|doi:|10\.\d{4,9}/|(?:gb/t|gb|iso|iec|en|astm|pef|ilcd)\b)"
)


def _is_path_like_ref(ref):
    raw = ref.split("#", 1)[0].strip()
    if not raw or _EXTERNAL_REF_RE.match(raw):
        return False
    base = _strip_dot_slash(raw)
    if not base:
        return False
    if base in ("models", "evidence", "notes"):
        return True
    if " " in base and not _CLAIM_PATH_SUFFIX_RE.search(base):
        return False
    return "/" in base or bool(_CLAIM_PATH_SUFFIX_RE.search(base))


def _evaluate_claim_refs(
    claims,
    *,
    exported_model_dirs,
    exported_model_relpaths,
    excluded_paths,
    exists_fn,
):
    missing = []
    restricted_hits = []
    forbidden_hits = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        cid = str(claim.get("id") or "?")
        for raw_ref in claim.get("evidence_refs") or []:
            if not isinstance(raw_ref, str) or not _is_path_like_ref(raw_ref):
                continue
            raw_path = raw_ref.split("#", 1)[0].strip()
            if _is_self_eval_or_opinion(raw_path):
                forbidden_hits.append(f"{cid}:{raw_ref}")
                continue
            if Path(raw_path).is_absolute() or ".." in Path(raw_path).parts:
                missing.append(f"{cid}:{raw_ref}")
                continue
            norm = _strip_dot_slash(raw_path)
            if (
                norm in excluded_paths
                or norm.removeprefix("evidence/") in excluded_paths
                or norm.removeprefix("notes/supplements/") in excluded_paths
            ):
                restricted_hits.append(f"{cid}:{raw_ref}")
                continue
            if norm in exported_model_dirs or norm in exported_model_relpaths:
                continue
            if exists_fn(norm):
                continue
            missing.append(f"{cid}:{raw_ref}")
    return missing, restricted_hits, forbidden_hits


def _check_claim_refs_in_staged(
    claims, staged, exported_model_dirs, exported_model_relpaths, excluded_paths
):
    staged_resolved = staged.resolve()

    def _exists_in_staged(norm):
        for c in (
            staged / norm,
            staged / "evidence" / norm,
            staged / "notes" / "supplements" / norm,
        ):
            try:
                c.resolve().relative_to(staged_resolved)
            except ValueError:
                continue
            if not c.is_symlink() and c.exists():
                return True
        return False

    missing, restricted_hits, _ = _evaluate_claim_refs(
        claims,
        exported_model_dirs=exported_model_dirs,
        exported_model_relpaths=exported_model_relpaths,
        excluded_paths=excluded_paths,
        exists_fn=_exists_in_staged,
    )
    return missing, restricted_hits


def _plan_advisories(plan, p=None, assembled=None):
    advisories = []
    bg = plan.get("background_db")
    if not (isinstance(bg, dict) and isinstance(bg.get("name"), str) and bg["name"].strip()):
        advisories.append(
            "plan.background_db is not declared (set {'name': ..., 'snapshot': ...} in plan before freeze so delivery.json and export-pkg manifest.json stay aligned)"
        )
    if p is not None:
        proj_path = Path(p)
        ent = proj_path / "enterprise"
        sf_path = ent / "shared-facts.json"
        if ent.is_dir() and not ent.is_symlink() and sf_path.is_file() and not sf_path.is_symlink():
            try:
                pending = shared_fact_list(proj_path).get("pending_rechecks", [])
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                advisories.append(
                    f"could not inspect enterprise/shared-facts.json for pending needs_recheck (non-blocking): {exc}"
                )
            else:
                if pending:
                    preview = ", ".join(
                        f"{item['fact_id']}:{item['product']}@v{item.get('version', 1)}"
                        for item in pending[:5]
                    )
                    suffix = f" (+{len(pending) - 5} more)" if len(pending) > 5 else ""
                    advisories.append(
                        f"{len(pending)} pending shared-fact needs_recheck item(s): {preview}{suffix} "
                        "(non-blocking; conditional delivery is allowed if disclosed honestly in release.limitations)"
                    )
        open_q = _open_questions_lines(proj_path)
        if open_q:
            advisories.append(
                f"{len(open_q)} open line(s) in enterprise/questions.md "
                "(non-blocking; disclose unresolved items in release.limitations / README if still open at delivery)"
            )
        if isinstance(assembled, dict):
            restricted_by_path, restricted_by_sha, _ = _collect_restricted_registry(
                proj_path, assembled
            )

            def _is_restricted(rel, file_sha):
                norm = Path(rel).as_posix().lstrip("./")
                return norm in restricted_by_path or file_sha.lower() in restricted_by_sha

            _, suppressed_files, exported_triplets, exported_model_dirs = (
                _collect_model_file_sets(assembled, plan, include_unassigned=False)
            )
            skip_evidence = suppressed_files | exported_triplets
            exported_model_relpaths = {_strip_dot_slash(rel) for _, rel in exported_triplets}
            excluded_paths = set()
            exportable_evidence = {}
            tidas_entries = []
            for lbl, fmap in sorted(assembled.get("files", {}).items()):
                for rel, digest_hex in sorted(fmap.items()):
                    if (lbl, rel) in skip_evidence:
                        continue
                    if _is_self_eval_or_opinion(rel) or rel.lower().endswith(".jsonl"):
                        continue
                    if _is_restricted(rel, digest_hex):
                        excluded_paths.add(_strip_dot_slash(rel))
                        continue
                    if rel in exportable_evidence:
                        if exportable_evidence[rel] == digest_hex:
                            continue
                        eff_rel = f"{lbl}/{rel}"
                    else:
                        exportable_evidence[rel] = digest_hex
                        eff_rel = rel
                    if rel.lower().endswith(".json"):
                        blob = proj_path / "trajectory/_files" / digest_hex
                        if blob.is_file() and not blob.is_symlink():
                            tidas_entries.append((eff_rel, blob.read_bytes()))
            for lbl in reversed(plan.get("materials", [])):
                m_path = proj_path / "trajectory" / lbl / "manifest.json"
                if m_path.is_file() and not m_path.is_symlink():
                    m_files = read(m_path).get("files", {})
                    for ef in ENTERPRISE_EXPORT_FILES:
                        if ef not in m_files or ef in exportable_evidence:
                            continue
                        ef_sha = m_files[ef]
                        if _is_restricted(ef, ef_sha):
                            excluded_paths.add(_strip_dot_slash(ef))
                            continue
                        exportable_evidence[ef] = ef_sha
            tidas_conflicts = _collect_tidas_conflicts(tidas_entries)
            if tidas_conflicts:
                preview = ", ".join(f"{c['kind']}:{c['id']}" for c in tidas_conflicts[:5])
                suffix = f" (+{len(tidas_conflicts) - 5} more)" if len(tidas_conflicts) > 5 else ""
                advisories.append(
                    f"{len(tidas_conflicts)} conflicting TIDAS UUID@version dataset(s) in exportable package scope: {preview}{suffix} "
                    "(export-pkg will reject duplicate UUID@version with differing content)"
                )
            allowed_supplements = set()
            for sup_name in plan.get("supplements", []):
                if not isinstance(sup_name, str) or _is_self_eval_or_opinion(sup_name):
                    continue
                sup_sha = (plan.get("sealed_supplements") or {}).get(sup_name, "")
                if not sup_sha:
                    sup_path = proj_path / sup_name
                    if sup_path.is_file() and not sup_path.is_symlink():
                        sup_sha = digest(sup_path)
                if _is_restricted(sup_name, sup_sha):
                    excluded_paths.add(_strip_dot_slash(sup_name))
                else:
                    allowed_supplements.add(sup_name)
            evidence_set = set(exportable_evidence)

            def _exists_in_plan(norm):
                stripped = norm.removeprefix("evidence/")
                return (
                    norm in ("models", "evidence", "notes", "notes/README.md")
                    or norm in evidence_set
                    or stripped in evidence_set
                    or norm.removeprefix("notes/supplements/") in allowed_supplements
                    or any(a.startswith(stripped + "/") for a in evidence_set)
                )

            missing_refs, restricted_refs, forbidden_refs = _evaluate_claim_refs(
                plan.get("declared_claims", []),
                exported_model_dirs=exported_model_dirs,
                exported_model_relpaths=exported_model_relpaths,
                excluded_paths=excluded_paths,
                exists_fn=_exists_in_plan,
            )
            if forbidden_refs:
                preview = ", ".join(forbidden_refs[:5])
                suffix = f" (+{len(forbidden_refs) - 5} more)" if len(forbidden_refs) > 5 else ""
                advisories.append(
                    f"{len(forbidden_refs)} declared_claims evidence_refs point to forbidden self_eval/opinion artifact(s): {preview}{suffix}"
                )
            if restricted_refs:
                preview = ", ".join(restricted_refs[:5])
                suffix = f" (+{len(restricted_refs) - 5} more)" if len(restricted_refs) > 5 else ""
                advisories.append(
                    f"{len(restricted_refs)} declared_claims evidence_refs point to excluded restricted source(s): {preview}{suffix}"
                )
            if missing_refs:
                preview = ", ".join(missing_refs[:5])
                suffix = f" (+{len(missing_refs) - 5} more)" if len(missing_refs) > 5 else ""
                advisories.append(
                    f"{len(missing_refs)} declared_claims evidence_refs not found in archived package scope: {preview}{suffix}"
                )
    return advisories


def freeze(p, version, plan):
    packet = assemble(p, {"expected_models": [], **plan})
    if "release" in plan:
        check(plan["release"]["version"] == version, "target version differs")
        check(
            not packet["warnings"] or plan["release"].get("limitations", "").strip(),
            "unexplained delivery gaps",
        )
    folder = child(p, "releases")
    folder.mkdir(exist_ok=True, mode=0o700)
    dest = child(folder, version)
    check(not dest.exists(), "release already exists")
    with tempfile.TemporaryDirectory(dir=folder) as raw:
        out = Path(raw)
        for f, expected in packet["plan"]["sealed_supplements"].items():
            side = out / "supplements"
            side.mkdir(exist_ok=True)
            (side / f).write_bytes(safe(p, f).read_bytes())
            check(digest(side / f) == expected, "supplement changed")
        write(out / "delivery.json", packet)
        for k in ("models", "sessions", "files"):
            write(out / (k + ".json"), packet[k])
        fingerprint = digest(out / "delivery.json")
        (out / "README.md").write_text(
            "# "
            + version
            + "\n\n"
            + plan["scope"]
            + "\n\n"
            + "\n".join(
                f"- {k} · {r['role']} · {r.get('label', '—')} · {r['reason']}"
                for k, r in plan["tasks"].items()
            )
            + f"\n\n计算目录 {len(packet['models'])} 个，缺件 {len(packet['warnings'])} 个。详见 delivery.json。\n\nSHA-256 `{fingerprint}`\n",
            encoding="utf-8",
        )
        os.rename(out, dest)
    return fingerprint


def verify(p, version, expected):
    folder = child(child(p, "releases"), version)
    entry = safe(folder, "delivery.json")
    check(digest(entry) == expected, "release fingerprint")
    obj = read(entry)
    check(
        obj["plan"].get("release", {}).get("version", version) == version,
        "version mismatch",
    )
    check(obj == assemble(p, obj["plan"], live=False), "snapshot mismatch")
    for k in ("models", "sessions", "files"):
        check(read(safe(folder, k + ".json")) == obj[k], "derived index mismatch")
    for name, value in obj["plan"]["sealed_supplements"].items():
        check(
            digest(safe(folder, "supplements/" + name)) == value, "changed supplement"
        )
    return expected


def verify_and_register(p, version, expected, extra_names=()):
    """Record a successful local handoff. Never start a study or publish the data."""
    verify(p, version, expected)
    entry = p / "releases" / version / "delivery.json"
    plan = read(entry)["plan"]
    check(digest(entry) == expected, "release changed during verification")
    names = aliases([*plan.get("aliases", []), *extra_names])
    index = safe(p.parent, ".release-index")
    folder = child(index, p.name)
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    dest = safe(folder, version + ".json")
    receipt = dict(
        schema="lca-handoff/1",
        project=p.name,
        version=version,
        aliases=names,
        sha256=expected,
    )
    # Publish a complete receipt exactly once, even for concurrent verification.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        draft = Path(tmp) / "receipt"
        write(draft, receipt)
        try:
            os.link(draft, dest)
        except FileExistsError:
            previous = read(safe(folder, dest.name))
            check(
                previous == {**receipt, "aliases": previous["aliases"]}
                and set(names) <= set(previous["aliases"]),
                "conflicting handoff receipt",
            )
    return expected


SELF_EVAL_SEGMENTS = {"self_eval", "self-eval", "evaluation", "distillation"}
OPINION_NAME_RE = re.compile(
    r"(?i)(?:^|[._-])(?:self[_-]?eval|self[_-]?check|critique|review[_-]?opinion)(?:$|[._-])"
)


def _is_self_eval_or_opinion(rel):
    parts = Path(rel).parts
    if any(part.lower() in SELF_EVAL_SEGMENTS for part in parts):
        return True
    return bool(OPINION_NAME_RE.search(Path(rel).name))


def _collect_restricted_registry(p, obj):
    """Collect external_upload_allowed=false entries from frozen and live evidence-registry.json."""
    by_path = {}
    by_sha = {}
    all_entries = []

    def _ingest(data):
        if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
            return
        for entry in data["sources"]:
            if not isinstance(entry, dict):
                continue
            allowed = entry.get("external_upload_allowed")
            if allowed is None and isinstance(entry.get("rights"), dict):
                allowed = entry["rights"].get("external_upload_allowed")
            if allowed is False:
                all_entries.append(entry)
                raw_path = entry.get("path") or entry.get("relpath") or ""
                if isinstance(raw_path, str) and raw_path.strip():
                    norm = Path(raw_path.strip()).as_posix().lstrip("./")
                    by_path[norm] = entry
                sha_val = entry.get("sha256")
                if isinstance(sha_val, str) and re.fullmatch(
                    r"[0-9a-fA-F]{64}", sha_val.strip()
                ):
                    by_sha[sha_val.strip().lower()] = entry

    for label in sorted(obj.get("files", {})):
        rel = "enterprise/evidence-registry.json"
        if rel in obj["files"][label]:
            expected_sha = obj["files"][label][rel]
            check(
                isinstance(expected_sha, str) and bool(re.fullmatch(r"[0-9a-f]{64}", expected_sha)),
                "invalid evidence-registry digest",
            )
            blob = safe(p, "trajectory/_files/" + expected_sha)
            check(digest(blob) == expected_sha, "evidence-registry blob mismatch")
            _ingest(json.loads(blob.read_bytes()))
    plan_obj = obj.get("plan") if isinstance(obj, dict) else None
    if isinstance(plan_obj, dict):
        for label in plan_obj.get("materials") or []:
            if not isinstance(label, str) or not label:
                continue
            m_path = p / "trajectory" / label / "manifest.json"
            if not m_path.is_file() or m_path.is_symlink():
                continue
            _, m_snap = snapshot(p, label)
            rel = "enterprise/evidence-registry.json"
            if rel in m_snap.get("files", {}):
                expected_sha = m_snap["files"][rel]
                check(
                    isinstance(expected_sha, str) and bool(re.fullmatch(r"[0-9a-f]{64}", expected_sha)),
                    "invalid evidence-registry digest",
                )
                blob = safe(p, "trajectory/_files/" + expected_sha)
                check(digest(blob) == expected_sha, "evidence-registry blob mismatch")
                _ingest(json.loads(blob.read_bytes()))
    ent_dir = p / "enterprise"
    if ent_dir.exists() or ent_dir.is_symlink():
        safe(p, "enterprise")
        live_reg = safe(p, "enterprise/evidence-registry.json")
        if live_reg.exists():
            _ingest(read(live_reg))
    return by_path, by_sha, all_entries


def _sanitize_evidence_payload(value, sanitize_fn, *, depth=0):
    if depth > 6:
        return "[truncated]"
    if isinstance(value, str):
        return sanitize_fn(value, max_len=500)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [
            _sanitize_evidence_payload(item, sanitize_fn, depth=depth + 1)
            for item in value[:50]
        ]
    if isinstance(value, dict):
        return {
            sanitize_fn(str(k), max_len=120): _sanitize_evidence_payload(
                v, sanitize_fn, depth=depth + 1
            )
            for k, v in value.items()
        }
    return sanitize_fn(str(value), max_len=500)


NON_TOOL_HISTORY_MAX_LEN = 16000
NON_TOOL_HISTORY_HEAD_LEN = 11000
NON_TOOL_HISTORY_TAIL_LEN = 4500


def _sanitize_history_text(raw_text, *, is_tool, sanitize_fn):
    """Sanitize visible history text while preserving tail caveats for long non-tool messages."""
    if not isinstance(raw_text, str):
        return None, None, False
    if is_tool:
        cleaned = sanitize_fn(raw_text, max_len=2000)
        return cleaned, None, False
    full_cleaned = sanitize_fn(raw_text, max_len=len(raw_text) + 256)
    full_sha = sha256(full_cleaned.encode("utf-8")).hexdigest()
    if len(full_cleaned) <= NON_TOOL_HISTORY_MAX_LEN:
        return full_cleaned, full_sha, False
    omitted = len(full_cleaned) - (NON_TOOL_HISTORY_HEAD_LEN + NON_TOOL_HISTORY_TAIL_LEN)
    head = full_cleaned[:NON_TOOL_HISTORY_HEAD_LEN]
    tail = full_cleaned[-NON_TOOL_HISTORY_TAIL_LEN:]
    combined = f"{head}\n...[truncated {omitted} chars; full_sha256={full_sha}]...\n{tail}"
    return combined, full_sha, True


def _normalize_history_event(
    row, *, version_str, child_sessions, fallback_at, sanitize_fn, anon_session=None
):
    if not isinstance(row, dict):
        return None
    ev = str(row.get("event") or row.get("kind") or "event")
    if ev in ("system", "developer", "reasoning", "thinking"):
        return None
    raw_text = row.get("text")
    if isinstance(raw_text, str) and raw_text.lstrip().startswith(
        ("# AGENTS.md instructions", "<environment_context>", "<SYSTEM_MESSAGE>")
    ):
        return None
    origin = row.get("origin")
    explicit_hitl = row.get("human_in_the_loop") if isinstance(row.get("human_in_the_loop"), bool) else None
    if ev == "user":
        actor = "user"
        if explicit_hitl is None and origin == "human":
            explicit_hitl = True
    elif ev == "agent_message_in":
        if origin == "proxy":
            actor = "proxy"
            explicit_hitl = False
        elif origin == "unknown":
            actor = "external_input"
            explicit_hitl = False
        elif origin in ("method", "system"):
            actor = "coordinator"
            explicit_hitl = False
        elif origin == "human":
            actor = "user"
            explicit_hitl = True
        else:
            actor = "subagent" if row.get("sender") in child_sessions else "coordinator"
    elif ev in (
        "assistant",
        "commentary",
        "final_answer",
        "agent_message",
        "agent_message_ref",
        "result",
    ):
        actor = "subagent" if row.get("session") in child_sessions else "assistant"
    elif ev in (
        "tool_call",
        "tool_result",
        "function_call",
        "custom_tool_call",
        "function_call_output",
        "custom_tool_call_output",
        "step",
        "command_execution",
        "file_change",
        "mcp_tool_call",
        "web_search",
        "collab_tool_call",
    ):
        actor = "tool"
    else:
        actor = "system"
    text_val, text_sha, text_truncated = _sanitize_history_text(
        raw_text, is_tool=(actor == "tool"), sanitize_fn=sanitize_fn
    )
    tool_val = row.get("name") or (row.get("kind") if actor == "tool" else None)
    if isinstance(tool_val, str):
        tool_val = sanitize_fn(tool_val, max_len=120)
    call_val = row.get("call") or row.get("id")
    if isinstance(call_val, str):
        call_val = sanitize_fn(call_val, max_len=120)
    turn_val = row.get("turn") if row.get("turn") is not None else row.get("step")
    ev_payload = (
        _sanitize_evidence_payload(row["evidence"], sanitize_fn)
        if row.get("evidence") is not None
        else None
    )
    out = dict(
        at=row.get("at") or fallback_at or "",
        actor=actor,
        kind=ev,
        text=text_val,
        tool=tool_val,
        call=call_val,
        turn=turn_val,
        version=version_str,
        evidence=ev_payload,
    )
    if anon_session:
        out["session"] = anon_session
    if isinstance(origin, str) and origin.strip():
        out["origin"] = origin.strip()
    if explicit_hitl is not None:
        out["human_in_the_loop"] = explicit_hitl
    if isinstance(row.get("forwarded_from"), str) and row["forwarded_from"].strip():
        out["forwarded_from"] = sanitize_fn(row["forwarded_from"].strip(), max_len=120)
    if isinstance(row.get("handoff_sha256"), str) and row["handoff_sha256"].strip():
        out["handoff_sha256"] = sanitize_fn(row["handoff_sha256"].strip(), max_len=128)
    if text_truncated:
        out["truncated"] = True
        out["text_sha256"] = text_sha
    return out


def _copy_self_eval_tree(src_root, dst_root):
    check(not src_root.is_symlink(), f"symlink in self_eval: {src_root}")
    if not src_root.is_dir():
        return
    stack = [src_root]
    while stack:
        cur = stack.pop()
        for entry in sorted(cur.iterdir(), key=lambda x: x.name):
            check(not entry.is_symlink(), f"symlink in self_eval: {entry}")
            if entry.is_dir():
                stack.append(entry)
            elif entry.is_file():
                rel = entry.relative_to(src_root)
                target = dst_root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(entry.read_bytes())


def _normalize_declared_claims(raw_claims, valid_products):
    check(isinstance(raw_claims, list), "declared_claims must be a list")
    valid_set = set(valid_products)
    seen_ids = set()
    normalized = []
    for item in raw_claims:
        check(isinstance(item, dict), "declared_claims entry must be a dict")
        entry = dict(item)
        raw_id = entry.get("id")
        check(
            isinstance(raw_id, str) and raw_id.strip(),
            "declared_claims entry requires non-empty id",
        )
        claim_id = raw_id.strip()
        check(claim_id not in seen_ids, f"duplicate declared_claims id: {claim_id}")
        seen_ids.add(claim_id)
        entry["id"] = claim_id

        if "claim_text" in entry and entry["claim_text"] is not None:
            raw_text = entry["claim_text"]
        elif "question" in entry and entry["question"] is not None:
            raw_text = entry.pop("question")
        elif "statement" in entry and entry["statement"] is not None:
            raw_text = entry.pop("statement")
        else:
            raw_text = None
        check(
            isinstance(raw_text, str) and raw_text.strip(),
            f"declared_claims entry {claim_id!r} requires non-empty claim_text",
        )
        entry["claim_text"] = raw_text.strip()

        if "products" in entry and entry["products"] is not None:
            raw_prods = entry["products"]
            check(
                isinstance(raw_prods, list) and bool(raw_prods),
                f"declared_claims entry {claim_id!r} requires non-empty products list",
            )
        elif "product" in entry and entry["product"] is not None:
            single_prod = entry.pop("product")
            check(
                isinstance(single_prod, str) and single_prod.strip(),
                f"declared_claims entry {claim_id!r} has invalid product",
            )
            raw_prods = [single_prod]
        else:
            raw_prods = list(valid_products)
        clean_prods = []
        for prod in raw_prods:
            check(
                isinstance(prod, str) and prod.strip() in valid_set,
                f"declared_claims entry {claim_id!r} references unknown product: {prod!r}",
            )
            p_clean = prod.strip()
            if p_clean not in clean_prods:
                clean_prods.append(p_clean)
        entry["products"] = clean_prods
        if not entry.get("kind") and isinstance(entry.get("claim_type"), str) and entry["claim_type"].strip():
            entry["kind"] = entry["claim_type"].strip()
        if "evidence_refs" in entry and entry["evidence_refs"] is not None:
            raw_erefs = entry["evidence_refs"]
            check(
                isinstance(raw_erefs, list)
                and all(isinstance(r, str) and bool(r.strip()) for r in raw_erefs),
                f"declared_claims entry {claim_id!r} has invalid evidence_refs",
            )
            clean_erefs = [r.strip() for r in raw_erefs]
            for r in clean_erefs:
                check(
                    not _is_self_eval_or_opinion(r.split("#", 1)[0].strip()),
                    f"declared_claims entry {claim_id!r} must not reference isolated self_eval/opinion artifact: {r!r}",
                )
            entry["evidence_refs"] = clean_erefs
        normalized.append(entry)
    return normalized


def export_package(
    p,
    version,
    out_dir,
    *,
    boundary=None,
    indicators=None,
    background_db=None,
    branch=None,
    include_self_eval=False,
    allow_empty_history=False,
    include_unassigned=False,
):
    """Export a Minimal Stable Delivery Package from a verified frozen release."""
    from production_audit import hygiene_scan, sanitize_text

    if boundary is not None:
        check(isinstance(boundary, str) and boundary.strip(), "boundary is required")
    if indicators is not None:
        check(
            isinstance(indicators, (list, tuple))
            and bool(indicators)
            and all(isinstance(i, str) and i.strip() for i in indicators),
            "indicators must be non-empty strings",
        )
    if background_db is not None:
        check(isinstance(background_db, dict), "background_db must be a dict")
    if branch is not None:
        check(isinstance(branch, str) and branch.strip(), "branch is required")
    folder = child(child(p, "releases"), version)
    entry = safe(folder, "delivery.json")
    check(entry.is_file(), "frozen delivery.json not found")
    release_sha = digest(entry)
    verify(p, version, release_sha)
    obj = read(entry)
    plan = obj["plan"]

    raw_boundary = boundary if boundary is not None else plan.get("boundary")
    check(
        isinstance(raw_boundary, str) and raw_boundary.strip(),
        "boundary is required (declare plan.boundary or pass --boundary; no silent default)",
    )
    resolved_boundary = raw_boundary.strip()

    raw_indicators = indicators if indicators is not None else plan.get("indicators")
    check(
        isinstance(raw_indicators, (list, tuple))
        and bool(raw_indicators)
        and all(isinstance(i, str) and i.strip() for i in raw_indicators),
        "indicators are required and must be non-empty strings (declare plan.indicators or pass --indicator; no silent default)",
    )
    ind_list = [i.strip() for i in raw_indicators]

    raw_bg_db = (
        background_db if background_db is not None else plan.get("background_db")
    )
    if raw_bg_db is None:
        resolved_bg_db = {}
    else:
        check(isinstance(raw_bg_db, dict), "background_db must be a dict")
        resolved_bg_db = dict(raw_bg_db)

    raw_branch = branch if branch is not None else plan.get("branch")
    if raw_branch is None:
        resolved_branch = "workbench-icml"
    else:
        check(isinstance(raw_branch, str) and raw_branch.strip(), "branch is required")
        resolved_branch = raw_branch.strip()

    out_path = Path(out_dir)
    check(
        not out_path.exists() and not out_path.is_symlink(),
        "export destination already exists",
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    check(not out_path.parent.is_symlink(), "symlink export parent")

    restricted_by_path, restricted_by_sha, restricted_entries = (
        _collect_restricted_registry(p, obj)
    )

    def _find_restriction(rel, file_sha):
        norm = Path(rel).as_posix().lstrip("./")
        if norm in restricted_by_path:
            return restricted_by_path[norm]
        return restricted_by_sha.get(file_sha.lower())

    with tempfile.TemporaryDirectory(dir=out_path.parent) as raw_stage:
        staged = Path(raw_stage)
        os.chmod(staged, 0o700)
        (staged / "models").mkdir(exist_ok=True)
        (staged / "evidence").mkdir(exist_ok=True)
        (staged / "notes").mkdir(exist_ok=True)

        # 1. Models (handle both native and flat layouts)
        expected_map, suppressed_model_files, _, exported_model_dirs = (
            _collect_model_file_sets(obj, plan, include_unassigned=include_unassigned)
        )
        has_explicit_expected = bool(expected_map)
        used_case_ids = set()
        exported_model_files = set()
        manifest_models = []
        excluded_unassigned = []

        for m in obj.get("models", []):
            label = m["label"]
            directory = m["directory"]
            layout = m["layout"]
            row = expected_map.get((label, directory))
            if has_explicit_expected and row is None and not include_unassigned:
                entry_ex = dict(
                    label=label,
                    directory=directory,
                    task=m.get("task"),
                    layout=layout,
                    products=list(m.get("products") or []),
                    reason="not_in_expected_models",
                )
                if m.get("missing"):
                    entry_ex["missing"] = list(m["missing"])
                excluded_unassigned.append(entry_ex)
                continue
            if m.get("missing"):
                continue
            if layout == "native":
                triplets = (
                    (directory + "/output/prepared.json", "prepared.json"),
                    (directory + "/output/result.json", "result.json"),
                    (directory + "/calc_lcia.json", "calc_lcia.json"),
                )
            else:
                triplets = (
                    (directory + "/prepared.json", "prepared.json"),
                    (directory + "/result.json", "result.json"),
                    (directory + "/lcia_25.json", "calc_lcia.json"),
                )
            if row:
                parts = [
                    str(row.get(k) or "").strip()
                    for k in ("product", "stage", "scenario")
                    if str(row.get(k) or "").strip()
                ]
                raw_case = "__".join(parts)
            else:
                raw_case = (
                    directory.removeprefix("runs/")
                    .replace("/work/", "__")
                    .replace("/", "__")
                )
            base_id = (
                re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_case)
                .strip("._-")[:80]
                .rstrip("._-")
                or "case"
            )
            case_id = base_id
            suffix_idx = 2
            while case_id in used_case_ids:
                suffix = f"_{suffix_idx}"
                case_id = f"{base_id[: 90 - len(suffix)]}{suffix}"
                suffix_idx += 1
            used_case_ids.add(case_id)

            model_dir = staged / "models" / case_id
            model_dir.mkdir(parents=True, exist_ok=True)
            for src_rel, dst_name in triplets:
                expected_sha = obj["files"][label][src_rel]
                blob = safe(p, "trajectory/_files/" + expected_sha)
                check(digest(blob) == expected_sha, f"model blob mismatch: {src_rel}")
                raw_bytes = blob.read_bytes()
                if dst_name == "calc_lcia.json":
                    try:
                        lcia_doc = json.loads(raw_bytes)
                    except ValueError:
                        lcia_doc = None
                    if isinstance(lcia_doc, dict) and isinstance(
                        lcia_doc.get("outputDirectory"), str
                    ):
                        raw_out_dir = lcia_doc["outputDirectory"]
                        if (
                            raw_out_dir.startswith(("/", "\\"))
                            or bool(re.match(r"^[A-Za-z]:[/\\]", raw_out_dir))
                            or "/" in raw_out_dir
                            or "\\" in raw_out_dir
                        ):
                            lcia_doc["outputDirectory"] = f"models/{case_id}"
                            raw_bytes = (
                                json.dumps(lcia_doc, ensure_ascii=False, indent=2) + "\n"
                            ).encode("utf-8")
                (model_dir / dst_name).write_bytes(raw_bytes)
                exported_model_files.add((label, src_rel))
            has_values = False
            if row and "values" in row:
                val_rel = row["values"]
                val_sha = obj["files"][label][val_rel]
                val_blob = safe(p, "trajectory/_files/" + val_sha)
                check(digest(val_blob) == val_sha, f"values blob mismatch: {val_rel}")
                (model_dir / "values.json").write_bytes(val_blob.read_bytes())
                exported_model_files.add((label, val_rel))
                has_values = True
            if row is not None:
                if row.get("product"):
                    prod_val = str(row["product"]).strip()
                elif m.get("products"):
                    prod_val = str(m["products"][0]).strip()
                else:
                    prod_val = str(plan["products"][0]["id"]).strip()
                model_entry = dict(
                    case=case_id,
                    product=prod_val,
                    directory=f"models/{case_id}",
                    stage=(row.get("stage") or "").strip() or resolved_boundary,
                    scenario=(row.get("scenario") or "").strip() or "baseline",
                    role=(row.get("role") or "").strip() or "baseline",
                    revision=(row.get("revision") or "").strip() or version,
                )
            else:
                cand_prods = [str(x).strip() for x in (m.get("products") or []) if str(x).strip()]
                prod_val = (
                    cand_prods[0]
                    if cand_prods
                    else str(plan["products"][0]["id"]).strip()
                )
                model_entry = dict(
                    case=case_id,
                    product=prod_val,
                    directory=f"models/{case_id}",
                    stage="unassigned",
                    scenario="unassigned",
                    role="unassigned",
                    revision="unassigned",
                    unassigned=True,
                )
                if len(cand_prods) > 1:
                    model_entry["candidate_products"] = cand_prods
            if has_values:
                model_entry["values"] = f"models/{case_id}/values.json"
            manifest_models.append(model_entry)

        # 2. Evidence (admitted non-model frozen files, excluding restricted & self_eval)
        skip_evidence_files = exported_model_files | suppressed_model_files
        excluded_restricted = []
        seen_excluded = set()
        written_evidence = {}
        for label in sorted(obj.get("files", {})):
            for rel, expected_sha in sorted(obj["files"][label].items()):
                if (label, rel) in skip_evidence_files:
                    continue
                if _is_self_eval_or_opinion(rel):
                    continue
                if rel.lower().endswith(".jsonl"):
                    continue
                restricted = _find_restriction(rel, expected_sha)
                if restricted is not None:
                    key = (rel, expected_sha)
                    if key not in seen_excluded:
                        seen_excluded.add(key)
                        excluded_restricted.append(
                            dict(
                                path=rel,
                                label=label,
                                sha256=expected_sha,
                                reason="external_upload_allowed=false",
                                source_id=restricted.get("id"),
                            )
                        )
                    continue
                blob = safe(p, "trajectory/_files/" + expected_sha)
                check(digest(blob) == expected_sha, f"evidence blob mismatch: {rel}")
                if rel in written_evidence:
                    if written_evidence[rel] == expected_sha:
                        continue
                    dst_rel = Path(label) / rel
                else:
                    dst_rel = Path(rel)
                    written_evidence[rel] = expected_sha
                dst_path = safe(staged / "evidence", dst_rel.as_posix())
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                dst_path.write_bytes(blob.read_bytes())

        # Include archived non-source enterprise governance files from materials snapshots
        # (reverse order so the latest snapshot wins; delivery.json stays untouched for verify compatibility).
        for label in reversed(plan.get("materials", [])):
            _, m_snap = snapshot(p, label)
            m_files = m_snap.get("files", {})
            for rel in ENTERPRISE_EXPORT_FILES:
                if rel not in m_files or rel in written_evidence:
                    continue
                expected_sha = m_files[rel]
                check(
                    isinstance(expected_sha, str) and bool(re.fullmatch(r"[0-9a-f]{64}", expected_sha)),
                    f"invalid enterprise digest: {rel}",
                )
                restricted = _find_restriction(rel, expected_sha)
                if restricted is not None:
                    key = (rel, expected_sha)
                    if key not in seen_excluded:
                        seen_excluded.add(key)
                        excluded_restricted.append(
                            dict(
                                path=rel,
                                label=label,
                                sha256=expected_sha,
                                reason="external_upload_allowed=false",
                                source_id=restricted.get("id"),
                            )
                        )
                    continue
                blob = safe(p, "trajectory/_files/" + expected_sha)
                check(digest(blob) == expected_sha, f"enterprise blob mismatch: {rel}")
                raw_bytes = blob.read_bytes()
                if rel == "enterprise/evidence-registry.json":
                    try:
                        reg_doc = json.loads(raw_bytes)
                    except (ValueError, UnicodeDecodeError):
                        reg_doc = None
                    if isinstance(reg_doc, dict):
                        reg_clean = _sanitize_json_strings(reg_doc, sanitize_text)
                        raw_bytes = (
                            json.dumps(reg_clean, ensure_ascii=False, indent=2) + "\n"
                        ).encode("utf-8")
                dst_path = safe(staged / "evidence", rel)
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                dst_path.write_bytes(raw_bytes)
                written_evidence[rel] = expected_sha

        tidas_conflicts = _find_tidas_conflicts_in_dir(staged / "evidence")
        check(
            not tidas_conflicts,
            "conflicting TIDAS dataset(s) with same UUID@version in package: "
            + json.dumps(tidas_conflicts, ensure_ascii=False),
        )

        # 3. Notes (sanitized README.md + sealed supplements + excluded restricted audit)
        readme_src = safe(folder, "README.md")
        if readme_src.is_file():
            readme_clean = sanitize_text(readme_src.read_text(encoding="utf-8"))
            (staged / "notes" / "README.md").write_text(readme_clean, encoding="utf-8")
        for sup_name, expected_sha in sorted(
            plan.get("sealed_supplements", {}).items()
        ):
            if _is_self_eval_or_opinion(sup_name):
                continue
            restricted = _find_restriction(sup_name, expected_sha)
            if restricted is not None:
                key = (sup_name, expected_sha)
                if key not in seen_excluded:
                    seen_excluded.add(key)
                    excluded_restricted.append(
                        dict(
                            path=sup_name,
                            label="supplements",
                            sha256=expected_sha,
                            reason="external_upload_allowed=false",
                            source_id=restricted.get("id"),
                        )
                    )
                continue
            src_sup = safe(folder, "supplements/" + sup_name)
            check(digest(src_sup) == expected_sha, f"supplement mismatch: {sup_name}")
            dst_sup = safe(staged / "notes", "supplements/" + sup_name)
            dst_sup.parent.mkdir(parents=True, exist_ok=True)
            dst_sup.write_bytes(src_sup.read_bytes())
        if excluded_restricted:
            write(
                staged / "notes" / "excluded_restricted_sources.json",
                dict(
                    schema="lca-excluded-sources/1",
                    excluded=excluded_restricted,
                ),
            )
        if excluded_unassigned:
            write(
                staged / "notes" / "excluded_unassigned_models.json",
                dict(
                    schema="lca-excluded-unassigned-models/1",
                    excluded=excluded_unassigned,
                ),
            )

        # 4. Sanitized history/events.jsonl + raw SHA-256 anchors
        raw_session_sha256 = {}
        sanitized_events = []
        timeline_coverages = set()
        seen_event_coords = set()
        session_alias_map = {}
        session_records = {}
        session_transitions = []

        def _anon_session_id(raw_sess):
            if not isinstance(raw_sess, str) or not raw_sess.strip():
                return None
            key = raw_sess.strip()
            alias = session_alias_map.get(key)
            if alias is None:
                alias = f"s{len(session_alias_map) + 1}"
                session_alias_map[key] = alias
            return alias

        for label in plan.get("timeline", []):
            m_path, m = snapshot(p, label)
            ev_path = safe(m_path.parent, "events.jsonl")
            ev_sha = digest(ev_path)
            check(ev_sha == m["events_sha256"], f"events mismatch: {label}")
            raw_session_sha256[label] = ev_sha
            if m.get("coverage"):
                timeline_coverages.add(str(m["coverage"]))
            snap_anon = _anon_session_id(m.get("session"))
            if snap_anon:
                srec = session_records.setdefault(
                    snap_anon,
                    {"session": snap_anon, "host": m.get("host"), "labels": []},
                )
                if label not in srec["labels"]:
                    srec["labels"].append(label)
            trans = m.get("session_transition")
            if isinstance(trans, dict):
                session_transitions.append({
                    "label": label,
                    "kind": trans.get("kind"),
                    "predecessor_label": trans.get("predecessor_label"),
                    "successor_session": snap_anon,
                    "handoff_from": trans.get("handoff_from"),
                    "handoff_sha256": trans.get("handoff_sha256"),
                })
            child_sessions = {
                c.get("session")
                for c in m.get("children", [])
                if isinstance(c, dict) and c.get("session")
            }
            fallback_at = m.get("created", "")
            snap_coord_counts = {}
            for line in ev_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                row_anon = snap_anon
                if isinstance(row, dict):
                    sess = row.get("session")
                    if isinstance(sess, str) and sess.strip():
                        row_anon = _anon_session_id(sess)
                    src = row.get("source")
                    ln = row.get("line")
                    if (
                        isinstance(sess, str)
                        and sess
                        and isinstance(src, str)
                        and src
                        and type(ln) is int
                    ):
                        ev_meta = row.get("evidence")
                        raw_inv = (
                            ev_meta.get("invocation_ref")
                            if isinstance(ev_meta, dict)
                            else None
                        )
                        inv_ref = raw_inv if isinstance(raw_inv, str) and raw_inv else None
                        base_coord = (sess, src, ln, inv_ref)
                        occ = snap_coord_counts.get(base_coord, 0)
                        snap_coord_counts[base_coord] = occ + 1
                        coord = (*base_coord, occ)
                        if coord in seen_event_coords:
                            continue
                        seen_event_coords.add(coord)
                norm = _normalize_history_event(
                    row,
                    version_str=version,
                    child_sessions=child_sessions,
                    fallback_at=fallback_at,
                    sanitize_fn=sanitize_text,
                    anon_session=row_anon,
                )
                if norm is not None:
                    sanitized_events.append(norm)
        if raw_session_sha256:
            hist_dir = staged / "history"
            hist_dir.mkdir(exist_ok=True)
            with (hist_dir / "events.jsonl").open("x", encoding="utf-8") as f:
                for ev in sanitized_events:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")

        # 5. Optional self_eval/ isolation export
        if include_self_eval:
            se_out = staged / "self_eval"
            se_out.mkdir(mode=0o700, exist_ok=True)
            for label in sorted(obj.get("files", {})):
                for rel, expected_sha in sorted(obj["files"][label].items()):
                    if _is_self_eval_or_opinion(rel):
                        blob = safe(p, "trajectory/_files/" + expected_sha)
                        check(
                            digest(blob) == expected_sha,
                            f"self_eval blob mismatch: {rel}",
                        )
                        dst_se = safe(se_out, f"archived/{label}/{rel}")
                        dst_se.parent.mkdir(parents=True, exist_ok=True)
                        dst_se.write_bytes(blob.read_bytes())
            if (p / "self_eval").exists():
                _copy_self_eval_tree(p / "self_eval", se_out / "project")
            runs_dir = p / "runs"
            if runs_dir.is_dir() and not runs_dir.is_symlink():
                for task_dir in sorted(runs_dir.iterdir(), key=lambda x: x.name):
                    if task_dir.is_symlink() or not task_dir.is_dir():
                        continue
                    task_se = task_dir / "self_eval"
                    if task_se.exists():
                        _copy_self_eval_tree(task_se, se_out / "runs" / task_dir.name)

        # 6. Manifest
        company = plan["aliases"][0] if plan.get("aliases") else p.name
        valid_product_ids = [r["id"] for r in plan["products"]]
        normalized_claims = _normalize_declared_claims(
            plan.get("declared_claims", []), valid_product_ids
        )
        exported_model_relpaths = {_strip_dot_slash(rel) for _, rel in exported_model_files}
        excluded_rel_paths = {_strip_dot_slash(item["path"]) for item in excluded_restricted}
        missing_claim_refs, restricted_claim_refs = _check_claim_refs_in_staged(
            normalized_claims,
            staged,
            exported_model_dirs,
            exported_model_relpaths,
            excluded_rel_paths,
        )
        check(
            not restricted_claim_refs,
            "declared_claims evidence_refs point to excluded restricted source(s): "
            + ", ".join(restricted_claim_refs),
        )
        check(
            not missing_claim_refs,
            "declared_claims evidence_refs missing from exported package: "
            + ", ".join(missing_claim_refs),
        )
        manifest_obj = dict(
            schema="lca-delivery-pkg/1",
            company=company,
            project=p.name,
            version=version,
            branch=resolved_branch,
            boundary=resolved_boundary,
            indicators=ind_list,
            background_db=resolved_bg_db,
            scope=plan["scope"],
            release_sha256=release_sha,
            products=plan["products"],
            models=manifest_models,
            declared_claims=normalized_claims,
        )
        history_obj = {}
        raw_timeline_lim = plan.get("timeline_limitation")
        lim_text = (
            raw_timeline_lim.strip()
            if isinstance(raw_timeline_lim, str) and raw_timeline_lim.strip()
            else ""
        )
        if raw_session_sha256:
            if not sanitized_events and not lim_text and not allow_empty_history:
                raise ValueError(
                    "selected timeline snapshots produced 0 events (e.g. captured with --link); "
                    "recapture with --thread, declare plan.timeline_limitation, or pass --allow-empty-history"
                )
            history_obj["events"] = "history/events.jsonl"
            history_obj["raw_session_sha256"] = raw_session_sha256
            history_obj["coverage"] = (
                next(iter(timeline_coverages))
                if len(timeline_coverages) == 1
                else ("mixed" if len(timeline_coverages) > 1 else "unknown")
            )
            history_obj["event_count"] = len(sanitized_events)
            if session_records:
                history_obj["sessions"] = list(session_records.values())
            if session_transitions:
                history_obj["transitions"] = session_transitions
        if lim_text:
            history_obj["limitation"] = lim_text
        if history_obj:
            manifest_obj["history"] = history_obj
        write(staged / "manifest.json", manifest_obj)

        # 7. Mandatory hygiene scan BEFORE atomic rename (zero leaks anywhere!)
        with tempfile.TemporaryDirectory() as reg_tmp:
            reg_path = None
            if restricted_entries:
                reg_path = Path(reg_tmp) / "effective-registry.json"
                write(
                    reg_path,
                    dict(schema="lca-evidence-registry/1", sources=restricted_entries),
                )
            scan = hygiene_scan(staged, registry_path=reg_path)
        check(
            scan["ok"],
            "hygiene scan failed: "
            + json.dumps(scan["violations"], ensure_ascii=False),
        )
        os.rename(staged, out_path)

    return dict(
        ok=True,
        out=str(out_path),
        version=version,
        release_sha256=release_sha,
        models=len(manifest_models),
        excluded_restricted=len(excluded_restricted),
        excluded_unassigned=len(excluded_unassigned),
        events=len(sanitized_events),
        hygiene=scan,
    )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="verb", required=True)
    for k in ("inventory", "check", "freeze", "verify"):
        q = sub.add_parser(k)
        q.add_argument("project")
        if k in ("freeze", "verify"):
            q.add_argument("version")
        if k in ("check", "freeze"):
            q.add_argument("plan", type=Path)
        if k == "verify":
            q.add_argument("sha256")
            q.add_argument(
                "--alias",
                action="append",
                default=[],
                help="首次核验旧包时补充企业名称，可重复",
            )
        if k == "freeze":
            q.add_argument(
                "--owner", required=True, help="responsible main session identifier"
            )
    exp = sub.add_parser(
        "export-pkg",
        help="export a verified Minimal Stable Delivery Package from a frozen release",
    )
    exp.add_argument("project")
    exp.add_argument("version")
    exp.add_argument("--out", required=True, type=Path, help="new output directory")
    exp.add_argument(
        "--boundary",
        default=None,
        help="system boundary declaration (required unless plan.boundary is declared; no silent default)",
    )
    exp.add_argument(
        "--indicator",
        action="append",
        default=None,
        help="indicator set ID (repeatable; required unless plan.indicators is declared; no silent default)",
    )
    exp.add_argument("--background-db-name", help="background database name")
    exp.add_argument("--background-db-snapshot", help="background database snapshot")
    exp.add_argument(
        "--branch",
        default=None,
        help="branch identifier (default: plan.branch or workbench-icml)",
    )
    exp.add_argument(
        "--include-self-eval",
        action="store_true",
        help="include project/run self_eval/ artifacts strictly under self_eval/",
    )
    exp.add_argument(
        "--allow-empty-history",
        action="store_true",
        help="allow exporting a timeline whose normalized events.jsonl is empty",
    )
    exp.add_argument(
        "--include-unassigned-models",
        action="store_true",
        help="export unassigned model directories not listed in expected_models (labeled unassigned)",
    )
    a = parser.parse_args()
    try:
        if a.verb in ("freeze", "verify", "export-pkg"):
            check(
                os.getenv("WORKBENCH_WORKER") in (None, "", "0"),
                "only the responsible main session may deliver",
            )
        p = project(a.project)
        if a.verb == "inventory":
            result = inventory(p)
        elif a.verb == "check":
            plan = read(a.plan)
            r = assemble(p, plan)
            advisories = _plan_advisories(plan, p, assembled=r)
            for note in advisories:
                sys.stderr.write(f"[lca-release advisory] {note}\n")
            result = dict(
                lock=r["lock"],
                models=r["models"],
                warnings=r["warnings"],
                advisories=advisories,
            )
        elif a.verb == "freeze":
            plan = read(a.plan)
            check(
                plan.get("release", {}).get("owner") == a.owner,
                "plan.release.owner mismatch",
            )
            for note in _plan_advisories(plan, p):
                sys.stderr.write(f"[lca-release advisory] {note}\n")
            result = freeze(p, a.version, plan)
        elif a.verb == "export-pkg":
            bg_db = None
            if a.background_db_name or a.background_db_snapshot:
                bg_db = {}
                if a.background_db_name:
                    bg_db["name"] = a.background_db_name
                if a.background_db_snapshot:
                    bg_db["snapshot"] = a.background_db_snapshot
            if bg_db is not None:
                entry_path = safe(child(child(p, "releases"), a.version), "delivery.json")
                if entry_path.is_file():
                    raw_plan = read(entry_path).get("plan")
                    frozen_bg = raw_plan.get("background_db") if isinstance(raw_plan, dict) else None
                    if bg_db != (frozen_bg if isinstance(frozen_bg, dict) else {}):
                        sys.stderr.write(
                            "[lca-release advisory] export-pkg --background-db-* differs from frozen plan.background_db; "
                            "declare background_db in plan before freeze so release and directory intake stay aligned.\n"
                        )
            result = export_package(
                p,
                a.version,
                a.out,
                boundary=a.boundary,
                indicators=a.indicator,
                background_db=bg_db,
                branch=a.branch,
                include_self_eval=a.include_self_eval,
                allow_empty_history=a.allow_empty_history,
                include_unassigned=a.include_unassigned_models,
            )
        else:
            result = verify_and_register(p, a.version, a.sha256, a.alias)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        IndexError,
        AttributeError,
        ArithmeticError,
    ) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
