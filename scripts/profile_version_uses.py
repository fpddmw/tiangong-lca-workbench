"""Host-only provenance and use screening for historical changes in a frozen snapshot."""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import open_frozen, read, save, lines, dump
from lci_bench.use_checks import model_edges, ports, many, exact_key
from lci_bench.use_replay import Replay
from lci_bench.work_orders import digest

KEY = re.compile(r"(?:process|lifecyclemodel)/[0-9a-f-]{36}", re.I)
REASON = re.compile(
    r"修正|更正|勘误|纠正|修复|上版|前版|原版|上一版|前序|改正|误写|更换|纠偏|修订|校正|换算错误|改为|"
    r"\b(?:correct(?:ion|ed|ing|s)|fix(?:ed|es|ing)|erratum|mistaken|previous version|replaced)\b",
    re.I,
)


def identifiers(doc, kind):
    found = set()

    def visit(x):
        if isinstance(x, list):
            for y in x:
                visit(y)
        if isinstance(x, dict):
            if x.get("@type") == kind + " data set":
                name = exact_key(kind, x)
                if name:
                    found.add(name)
            for y in x.values():
                visit(y)

    visit(doc)
    return sorted(found)


def change_notes(doc):
    z = doc["processDataSet"]["processInformation"]["dataSetInformation"]
    texts = [
        v.get("#text", "") if isinstance(v, dict) else str(v) for v in many(z.get("common:generalComment"))
    ]
    texts = [t for t in texts if REASON.search(t)]
    return (next((v for v in texts if re.search("[一-龥]", v)), None) or next(iter(texts), ""))[:900]


def profile(snap, quality, out):
    a = out / "intake"
    old = read(a / "revision_candidates.csv")
    previous = [r for r in old if r["recoverable"] == "True"]
    known = set()
    for n in (
        "graph_cases",
        "trace",
        "consumers",
        "revision_audit",
        "dossiers",
        "graph_sources",
        "amendments",
        "result_links",
        "originals",
    ):
        p = quality / (n + ".csv")
        if p.exists():
            known.update(KEY.findall(p.read_text(encoding="utf-8-sig")))
    for p in (out / "cases").glob("CASE-*/private/*.json"):
        known.update(KEY.findall(p.read_text()))
    for p in (out / "cases").glob("CASE-*/public/*.json"):
        known.update(KEY.findall(p.read_text()))
    replay = Replay(snap)
    cache = replay.cache
    get = cache.get_payload
    uses = defaultdict(list)
    supplied = defaultdict(list)
    links = defaultdict(list)
    edge_ledger = []
    controls = defaultdict(list)
    db = open_frozen(snap / "lci_store.sqlite")
    try:
        labels = {
            k: (cn or en, g)
            for k, cn, en, g in db.execute(
                "select key,name_zh,name_en,location from entities where kind='process'"
            )
        }
        for key, raw in db.execute(
            "select key,payload_json from payloads where key like 'process/%' order by key"
        ):
            for p in ports(json.loads(raw)):
                if not p["positive"] or not p["flow"]:
                    continue
                if p["direction"] == "Input" and not p["reference"]:
                    uses[p["flow"]].append(dict(consumer=key, **p))
                if p["reference"] and p["direction"] == "Output":
                    supplied[p["flow"]].append(key)
        for model, raw in db.execute(
            "select key,payload_json from payloads where key like 'lifecyclemodel/%' order by key"
        ):
            for e in model_edges(json.loads(raw)):
                q = dict(
                    id=digest([model, e])[:16],
                    model=model,
                    kind="explicit",
                    consumer=e["downstream"],
                    flow=e["flow"],
                    instance=e["to_id"],
                    intent="preserve",
                    preserve_supplier=e["upstream"],
                )
                state = replay.probe(q)
                check = dict(
                    model=model,
                    upstream=e["upstream"],
                    supplier_instance=e["from_id"],
                    downstream=e["downstream"],
                    consumer_instance=e["to_id"],
                    flow=e["flow"],
                    destination=e["input_flow"],
                    status=state["status"],
                    reason=state["reason"],
                    branches=len(state.get("consumers", [])),
                    supply=state.get("supply"),
                    branch_demand=state.get("branch_demand"),
                    total_demand=state.get("demand"),
                    unit=state.get("unit"),
                    relative_gap=state.get("relative_gap"),
                    id=q["id"],
                )
                edge_ledger.append(check)
                if state["status"] == "passed":
                    controls[model].append(q)
                if (
                    e["flow"]
                    and e["input_flow"] == e["flow"]
                    and e["upstream"] in supplied[e["flow"]]
                    and any(x["consumer"] == e["downstream"] for x in uses[e["flow"]])
                ):
                    links[e["upstream"]].append(dict(probe=q, observed=check))
    finally:
        db.close()
    save(a / "explicit_routes.csv", edge_ledger)
    details = []
    ledger = []
    for r in previous:
        oldkey, newkey = r["previous"], r["current"]
        family = oldkey.partition("@")[0]
        x, y = get(oldkey), get(newkey)
        output = [p for p in ports(x) if p["reference"] and p["positive"] and p["direction"] == "Output"]
        f = output[0]["flow"] if len(output) == 1 else None
        candidates = [u for u in uses[f] if u["consumer"].partition("@")[0] != family]
        producer_families = {k.partition("@")[0] for k in supplied[f]}
        sole = producer_families == {family}
        group_links = [e for e in links.get(oldkey, []) if e["probe"]["consumer"].partition("@")[0] != family]
        healthy = [
            q
            for p in group_links
            for q in controls[p["probe"]["model"]]
            if q["preserve_supplier"].partition("@")[0] != family
            and q["consumer"].partition("@")[0] != family
        ]
        historic = sorted({p["probe"]["model"].partition("@")[0] for p in group_links} & known)
        notes = change_notes(y)
        record = cache.entities_by_key[newkey]
        prior = cache.entities_by_key[oldkey]
        assert r["old_sha"] == prior["payload_sha256"] and r["new_sha"] == record["payload_sha256"]
        d = dict(
            previous=oldkey,
            current=newkey,
            activity=labels[newkey][0],
            geography=labels[newkey][1],
            changed=bool(int(r["added_or_changed"]) or int(r["removed_or_changed"])),
            previous_qref=f,
            other_exact_input_versions=len(candidates),
            other_input_families=len({u["consumer"].partition("@")[0] for u in candidates}),
            sole_output_family=sole,
            linked_instances=len(group_links),
            healthy_other_connections=len({p["id"] for p in healthy}),
            correction_language=bool(notes),
            prior_screen_hit=family in known or bool(historic),
            usage="explicit" if group_links else ("input_only" if candidates else "not_found"),
            release="hold",
        )
        ledger.append(d)
        details.append(
            dict(
                **d,
                old_sha=r["old_sha"],
                new_sha=r["new_sha"],
                policy="unconfirmed_revision_candidate",
                original_sources=identifiers(x, "source"),
                updated_sources=identifiers(y, "source"),
                prior_screen_models=historic,
                revision_note=notes,
                explicit=group_links,
                controls=healthy,
                inputs=candidates[:5],
            )
        )
    save(a / "revision_uses.csv", ledger)
    lines(a / "revision_uses.internal.jsonl", details)

    def tally(data):
        return dict(
            pairs=len(data),
            explicit=sum(bool(d["linked_instances"]) for d in data),
            consumer_input_only=sum(d["usage"] == "input_only" for d in data),
            no_observed_input=sum(d["usage"] == "not_found" for d in data),
            single_provider_input_only=sum(
                d["usage"] == "input_only" and d["sole_output_family"] for d in data
            ),
            change_language=sum(d["correction_language"] for d in data),
            previous_screen_markers=sum(d["prior_screen_hit"] for d in data),
            direct_change_and_control=sum(
                d["correction_language"] and d["usage"] == "explicit" and d["healthy_other_connections"] > 0
                for d in data
            ),
        )

    result = {
        "all": tally(ledger),
        "changed": tally([d for d in ledger if d["changed"]]),
        "recorded_explicit_edges": len(edge_ledger),
        "edge_observations": dict(Counter(x["reason"] for x in edge_ledger)),
        "multi_branch_usable_groups": len(
            {(x["model"], x["supplier_instance"], x["flow"]) for x in edge_ledger if x["branches"] > 1}
        ),
        "limits": "A matching input is not an observed purchase. An author note is a lead, never a validated change request.",
    }
    dump(a / "revision_screen.json", result)
    print(result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("snap", "quality", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    profile(**vars(p.parse_args()))
