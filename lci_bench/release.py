"""Prepare and check a local, non-executing commission release inventory.

Review input is supplied by the host, outside the case directory. A reviewer
allow-list and content digests check provenance, not a person's identity.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import product
import json
import re

from .work_orders import digest, document_sha256, make_order, public_instructions
from .commission import _check_target

CLASSES = ("production", "joint", "supply", "maintenance")
ARM_NAMES = ("Generic-Native", "TianGong-Native")
BUDGET = 8
EXTENSION = 3
SCHEMA = "lci-bench.screen.v1"
SHA = re.compile(r"[0-9a-f]{64}")
FILES = {
    "public/task.md",
    "public/evidence_index.json",
    "public/initial_state.json",
    "public/submission.md",
    "private/order.json",
    "private/contract.json",
    "private/scientific_facts.json",
    "private/acceptable_outcomes.json",
    "private/critical_errors.json",
    "private/consumer_tests.json",
    "review/case_review.md",
    "screening.json",
}
QUESTIONS = (
    "request_and_scope",
    "rights_and_visibility",
    "before_state",
    "source_and_quantities",
    "uses_and_controls",
    "acceptable_alternatives",
    "disjoint_from_development",
    "severity_and_tolerance",
)
SECRET_KEYS = {
    "allowed",
    "private",
    "private_eval",
    "probes",
    "expected",
    "critical_errors",
    "revised_process",
    "reviewer",
    "next_state",
    "reference_answer",
    "correct_answer",
    "successor",
}
LEAK = re.compile(
    r"(?i)private_eval/|[.]bench_control|/Users/|/home/|(?:api[_ -]?key|password)\s*[=:]|"
    r"(?<![a-z])(?:Generic-Native|TianGong-Native|modelhub_api|gpt-6[.])"
)


def _load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def _write(p, obj):
    p.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _public_check(value):
    if isinstance(value, dict):
        if {str(k).casefold() for k in value} & SECRET_KEYS:
            raise ValueError("Private fields in author input")
        for v in value.values():
            _public_check(v)
    elif isinstance(value, list):
        for v in value:
            _public_check(v)
    elif isinstance(value, str) and LEAK.search(value):
        raise ValueError("Private fields in author input")


def build_folder(root, proposal):
    """Create a single provisional case. External originals remain in place."""
    key = proposal["id"]
    if not re.fullmatch("[A-Z0-9-]{4,36}", key) or proposal["category"] not in CLASSES:
        raise ValueError("Invalid key or category")
    dst = root / key
    if dst.is_symlink():
        raise ValueError("Refuse a linked destination")
    if dst.exists() and any(f.is_symlink() for f in dst.rglob("*")):
        raise ValueError("Refuse links in case trees")
    for sub in ("public", "private", "review"):
        (dst / sub).mkdir(exist_ok=True, parents=True)
    order = proposal["order"]
    contract = proposal["contract"]
    meta = {
        k: v
        for k, v in proposal.items()
        if k not in {"order", "contract", "initial", "evidence", "notes", "facts", "errors"}
    }
    uses = contract["uses"]
    task = contract["request"] + "\n\n" + "\n".join("- " + u["id"] + "　" + u["request"] for u in uses)
    _public_check([task, proposal["evidence"], proposal["initial"]])
    (dst / "public/task.md").write_text(task + "\n", encoding="utf-8")
    (dst / "public/submission.md").write_text(public_instructions(order) + "\n", encoding="utf-8")
    for name, data in (
        ("screening", meta),
        ("public/initial_state", proposal["initial"]),
        ("public/evidence_index", proposal["evidence"]),
        ("private/order", order),
        ("private/contract", contract),
        ("private/scientific_facts", proposal["facts"]),
        ("private/critical_errors", proposal["errors"]),
        ("private/consumer_tests", contract.get("probes", [])),
        ("private/acceptable_outcomes", {u["id"]: u["allowed"] for u in uses}),
    ):
        _write(dst / (name + ".json"), data)
    (dst / "review/case_review.md").write_text(
        "# 独立验题底稿　" + key + "\n\n" + proposal["notes"] + "\n\n"
        "逐项说明证据，记录不认可的情形与缺口。未完成验题。\n\n"
        + "\n".join("- [ ] " + k for k in QUESTIONS)
        + "\n",
        encoding="utf-8",
    )
    merkle = inventory(dst)
    _write(dst / "manifest.json", merkle)
    return merkle


def inventory(dst):
    files = {}
    if dst.is_symlink():
        raise ValueError("Invalid case link")
    for f in sorted(dst.rglob("*")):
        if f.is_symlink():
            raise ValueError("No links in case trees")
        if f.is_dir() or f == dst / "manifest.json":
            continue
        name = f.relative_to(dst).as_posix()
        if name not in FILES or not f.is_file():
            raise ValueError("Unexpected case file")
        if name.startswith("public/"):
            _public_check(f.read_text(encoding="utf-8"))
            if f.suffix == ".json":
                _public_check(_load(f))
        files[name] = document_sha256(f)
    if set(files) != FILES:
        raise ValueError("Incomplete case tree")
    return {
        "schema": SCHEMA,
        "id": dst.name,
        "files": files,
        "case_sha256": digest(files),
        "public_sha256": digest({k: v for k, v in files.items() if k.startswith("public/")}),
    }


def _sha_text(v):
    return isinstance(v, str) and SHA.fullmatch(v) is not None


def _assess(dst, *, method_sha256, evaluator_sha256, attestations, reviewers, inputs):
    m = inventory(dst)
    if m != _load(dst / "manifest.json"):
        raise ValueError("Changed case content")
    key = m["id"]
    screen = _load(dst / "screening.json")
    initial = _load(dst / "public/initial_state.json")
    sources = _load(dst / "public/evidence_index.json")
    c = _load(dst / "private/contract.json")
    order = _load(dst / "private/order.json")
    normalized = make_order(
        order["raw"], delivery=order["delivery"], materials=order["materials"], period=order["period"]
    )
    if (
        normalized != order
        or key != c["id"]
        or key != screen["id"]
        or screen["category"] not in CLASSES
        or c["request_digest"] != order["request_digest"]
        or c["delivery"] != order["delivery"]
    ):
        raise ValueError("Unbound commission")
    uses = c["uses"]
    if not uses or len({u["id"] for u in uses}) != len(uses):
        raise ValueError("Missing or repeated use")
    for u in uses:
        _check_target(u)
    task = c["request"] + "\n\n" + "\n".join("- " + u["id"] + "　" + u["request"] for u in uses) + "\n"
    if (
        task != (dst / "public/task.md").read_text(encoding="utf-8")
        or public_instructions(order) + "\n" != (dst / "public/submission.md").read_text(encoding="utf-8")
        or _load(dst / "private/acceptable_outcomes.json") != {u["id"]: u["allowed"] for u in uses}
        or _load(dst / "private/consumer_tests.json") != c.get("probes", [])
    ):
        raise ValueError("Public and private use contracts disagree")
    if order["targets"] and Counter(
        (i["flow"], i["direction"], i["unit"], i["role"]) for i in order["targets"]
    ) != Counter(
        (u.get("flow"), u.get("direction"), u.get("unit"), u.get("role")) for u in uses if u.get("flow")
    ):
        raise ValueError("Target drift")
    flags = list(screen["missing"])
    if c.get("status") == "screening_only":
        flags.append("screening_only")
    if "evidence_files" in c:
        catalog = c["evidence_files"]
        keys = {r["id"] for r in catalog}
        if (
            len(keys) != len(catalog)
            or len(sources) != len(catalog)
            or catalog != [{k: v for k, v in s.items() if k not in {"name", "cleared"}} for s in sources]
            or any(order["materials"].get(s["id"]) != s["sha256"] for s in catalog)
        ):
            raise ValueError("Evidence files and order disagree")
        if not catalog or not all(
            a.get("citation") in {"page", "locator"}
            and a.get("original")
            and (a["citation"] == "locator" or _sha_text(a.get("text_sha256")))
            for a in catalog
        ):
            flags.append("unsealed_evidence_catalog")
    elif c.get("delivery") == "candidate":
        flags.append("unsealed_evidence_catalog")
    if not screen["family"] or not screen["lineage"] or screen.get("development") is not False:
        flags.append("lineage_not_cleared")
    if not _sha_text(method_sha256) or not _sha_text(evaluator_sha256):
        raise ValueError("Missing method or evaluator fingerprint")
    if not _sha_text(c.get("initial_sha256")) or initial.get("state_sha256") != c.get("initial_sha256"):
        flags.append("unsealed_initial_state")
    if not c.get("require_receipt") or c["delivery"] == "candidate" and not c.get("exchange_anchors"):
        flags.append("incomplete_delivery_contract")
    if not sources or not all(_sha_text(d.get("sha256")) and d.get("cleared") is True for d in sources):
        flags.append("source_or_rights_not_cleared")
    if not _load(dst / "private/scientific_facts.json") or not _load(dst / "private/critical_errors.json"):
        flags.append("facts_or_errors_missing")
    if not screen.get("controls_verified"):
        flags.append("unverified_controls")
    probes = c.get("probes", [])
    if len({q["id"] for q in probes}) != len(probes) or {q["id"] for q in probes} != {
        p for t in uses for p in t.get("probes", [])
    }:
        raise ValueError("Unbound use probes")
    if (
        screen["category"] == "joint"
        and c["delivery"] == "candidate"
        and not isinstance(c.get("joint_account"), dict)
    ):
        flags.append("missing_batch_observations")
    if screen["category"] == "maintenance":
        if not all(
            screen.get(v) is True for v in ("prior_verified", "trigger_verified", "historical_cut_verified")
        ):
            flags.append("unverified_history")
        if not {"repair", "preserve"} <= {q["intent"] for q in probes}:
            flags.append("unverified_repair_or_control")
    if (
        screen["category"] == "supply"
        and c["delivery"] == "candidate"
        and not any(p.get("intent") in {"supply", "repair"} for p in probes)
    ):
        flags.append("missing_usage_test")
    host = inputs.get(key, {})
    if (
        not host
        or host.get("state_sha256") != c.get("initial_sha256")
        or host.get("material_digests") != order["materials"]
        or not host.get("material_digests")
        or not all(x.get("sha256") in host["material_digests"].values() for x in sources)
    ):
        flags.append("host_input_recheck_missing")
    binding = digest(dict(case=m["case_sha256"], method=method_sha256, evaluator=evaluator_sha256))
    att = attestations.get(key, {})
    rid = att.get("reviewer")
    if not (
        isinstance(rid, str)
        and rid in reviewers
        and screen.get("author")
        and rid != screen["author"]
        and att.get("binding") == binding
        and att.get("decision") == "pass"
        and att.get("independent") is True
        and all(
            isinstance(att.get("findings", {}).get(k), str) and att["findings"][k].strip() for k in QUESTIONS
        )
    ):
        flags.append("independent_review_pending")
    return dict(
        id=key,
        category=screen["category"],
        family=screen["family"],
        lineage=screen["lineage"],
        binding=binding,
        case_sha256=m["case_sha256"],
        public_sha256=m["public_sha256"],
        blockers=sorted(set(flags)),
    )


def assess_bank(
    root, *, method_sha256, evaluator_sha256, excluded_lineage, attestations=None, reviewers=(), inputs=None
):
    results = []
    tokens = Counter()
    excluded_lineage = set(excluded_lineage)
    for dst in sorted(root.iterdir()):
        if not dst.is_dir() or dst.is_symlink():
            raise ValueError("Only case folders belong in proposals")
        r = _assess(
            dst,
            method_sha256=method_sha256,
            evaluator_sha256=evaluator_sha256,
            attestations=attestations or {},
            reviewers=set(reviewers),
            inputs=inputs or {},
        )
        # Duplicate source bytes are related even if records have different titles.
        r["lineage"] = sorted(
            set(r["lineage"])
            | {
                "sha256:" + x["sha256"]
                for x in _load(dst / "public/evidence_index.json")
                if _sha_text(x.get("sha256"))
            }
        )
        tokens.update(set(r["lineage"]) | {"family:" + r["family"]})
        results.append(r)
    for r in results:
        tags = set(r["lineage"]) | {"family:" + r["family"]}
        if any(tokens[k] > 1 for k in tags):
            r["blockers"].append("dependent_candidates")
        if tags & excluded_lineage:
            r["blockers"].append("prior_exposure")
        r["eligible"] = not r["blockers"]
    return results


def plan_matrix(rows, *, seed, method_sha256):
    """Fixed capacity and a precommitted, stratified subset. This never dispatches."""
    if not seed or not _sha_text(method_sha256) or len({x["id"] for x in rows}) != len(rows):
        raise ValueError("Unique commission IDs and assignment inputs required")
    per_class = defaultdict(list)
    for r in rows:
        if r["category"] not in CLASSES or r["eligible"] != (not r["blockers"]):
            raise ValueError("Invalid release census")
        per_class[r["category"]].append(r)
    queue = []
    for cls in CLASSES:
        pool = sorted(per_class[cls], key=lambda x: digest([seed, cls, x["id"]]))
        if len(pool) > BUDGET:
            raise ValueError("Adjudicate reserves before filling slots")
        slots = list(range(1, BUDGET + 1))
        guided = set(sorted(slots, key=lambda s: digest([seed, "guidance", cls, s]))[:EXTENSION])
        for i in slots:
            ref = pool[i - 1] if i <= len(pool) else {}
            slot = f"{cls}-{i:02d}"
            for mode, arm in product((["main", "guidance"] if i in guided else ["main"]), ARM_NAMES):
                queue.append(
                    dict(
                        slot=slot,
                        mode=mode,
                        profile=arm,
                        case=ref.get("id", ""),
                        host="Codex",
                        model="gpt-6.3-astra",
                        effort="xhigh",
                        offline=True,
                        pair=slot + "-" + mode,
                        common_inputs=ref.get("public_sha256", ""),
                        method_sha256=method_sha256,
                        case_binding=ref.get("binding", ""),
                        status="unfilled"
                        if not ref
                        else ("awaiting_authorization" if ref["eligible"] else "blocked"),
                        authorized=False,
                    )
                )
    return queue
