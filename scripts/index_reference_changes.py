"""Audit two official openLCA Derby exports (read-only) and their public change log.

Optional developer dependencies: a JDK 21 runtime, JPype and derby{,shared}
10.17.1.0. No local installation into the benchmark environment. Staging of a
temporary wrapper adds the database name required by Derby's read-only jar URL.
Keep both originals, normalized differences and evidence on the host.
"""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import re
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import dump, save, lines
from lci_bench.work_orders import document_sha256, digest

JARS = {
    "derby.jar": "764e4c133f860a8876e835ef2306efecad27a742d27f05bc4bce669432c6b397",
    "derbyshared.jar": "fb68bab30785375c1f8cb5e9583b349750f8904d6f7ee15ce8e1c30b6be30ef4",
}
FILES = ["uslci_v1.2026-06.0_olca2_6_1.zolca", "uslci_v1.2026-09.0_olca2_7_1.zolca"]


def connect(path, work):
    import jpype

    wrapped = work / (path.name + ".jar")
    with zipfile.ZipFile(path) as z, zipfile.ZipFile(wrapped, "x", compression=zipfile.ZIP_STORED) as jar:
        if sum(p.file_size for p in z.infolist()) > 180_000_000:
            raise ValueError("Unrecognized archive size")
        for p in z.namelist():
            if re.fullmatch(r"(?:seg0|log)/[A-Za-z0-9._-]+|service\.properties", p):
                jar.writestr("db/" + p, z.read(p))
    url = f"jdbc:derby:jar:({wrapped})db"
    db = jpype.JClass("org.apache.derby.iapi.jdbc.AutoloadedDriver")().connect(
        url, jpype.java.util.Properties()
    )
    db.setReadOnly(True)
    if not db.isReadOnly():
        raise ValueError("Refusing a writable connection")
    return db


def query(db, sql):
    stmt = db.createStatement()
    rs = stmt.executeQuery(sql)
    cols = range(1, rs.getMetaData().getColumnCount() + 1)
    try:
        while rs.next():
            yield tuple(rs.getString(i) for i in cols)
    finally:
        rs.close()
        stmt.close()


def load_db(db):
    procs = {}
    for key, name, version, library, d in query(
        db, "SELECT REF_ID, NAME, VERSION, LIBRARY, DESCRIPTION FROM TBL_PROCESSES"
    ):
        if not key or key in procs:
            raise ValueError("Missing or nonunique process UUID")
        procs[key] = dict(name=name, version=version, library=library, text_hash=digest([name, d]), ports=[])
    sql = """SELECT p.ref_id, f.ref_id, e.is_input, u.ref_id, u.name, e.resulting_amount_value,
               e.resulting_amount_formula, s.ref_id, e.avoided_product, f.flow_type,
               CASE WHEN p.f_quantitative_reference=e.id THEN 1 ELSE 0 END,
               e.internal_id, f.name, e.f_default_provider
           FROM tbl_exchanges e JOIN tbl_processes p ON p.id=e.f_owner
           LEFT JOIN tbl_flows f ON f.id=e.f_flow LEFT JOIN tbl_units u ON u.id=e.f_unit
           LEFT JOIN tbl_processes s ON s.id=e.f_default_provider"""
    for k, flow, d, unit, uname, qty, formula, sup, avoid, kind, ref, eid, name, provider_id in query(
        db, sql
    ):
        port = dict(
            flow=flow,
            unit=unit,
            unit_name=uname,
            input=(d == "1"),
            reference=(ref == "1"),
            amount=qty,
            formula=formula or "",
            provider=sup or "",
            avoided=(avoid == "1"),
            kind=kind,
            exchange_id=eid,
            name=name,
            missing_provider=provider_id not in (None, "0") and not sup,
        )
        procs[k]["ports"].append(port)
    return procs


def signature(x):
    return tuple(x[k] for k in ("flow", "unit", "input", "reference", "avoided", "kind"))


def amount(x):
    if x["amount"] is None:
        return ""
    value = Decimal(x["amount"])
    if not value.is_finite():
        raise ValueError("Nonfinite inventory")
    return str(value.normalize()) if value else "0"


def view(items, include):
    def values(x):
        return tuple(amount(x) if k == "amount" else x[k] for k in include)

    return Counter(signature(x) + values(x) for x in items)


def unique(items):
    by = defaultdict(list)
    for x in items:
        by[signature(x)].append(x)
    return {k: v[0] for k, v in by.items() if len(v) == 1}


def audit_pair(before, after, log, out):
    out.mkdir(exist_ok=True, parents=True)
    change = defaultdict(list)
    for i, line in enumerate(log.read_text(encoding="utf-8-sig").splitlines(), 1):
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) >= 5 and parts[0] == "v1.2026-09.0" and parts[1] in ("Process", "Processes"):
            change[parts[4].lower()].append((i, parts[2], parts[5] if len(parts) > 5 else ""))
    bg = {k for k, p in before.items() if p["library"]}
    old = {k for k in before if k not in bg}
    new = {k for k, p in after.items() if not p["library"]}
    shared = old & new
    consumers = []
    downstream = defaultdict(set)
    for u in old:
        for e in before[u]["ports"]:
            if e["input"] and e["provider"]:
                downstream[e["provider"]].add(u)
    summary = []
    for k in sorted(old | new):
        a, b = before.get(k), after.get(k)
        item = b or a
        entry = dict(
            uuid=k,
            name=item["name"],
            previous=a["version"] if a else "",
            current=b["version"] if b else "",
            change_log_rows="|".join(str(i) for i, _, _ in change.get(k, [])),
            old_consumers=len(downstream[k]),
            old_ports=len(a["ports"]) if a else 0,
            new_ports=len(b["ports"]) if b else 0,
        )
        if k not in shared:
            summary.append(dict(entry, status="added" if k in new else "removed"))
            continue
        xs, ys = a["ports"], b["ports"]
        ports_equal = view(xs, []) == view(ys, [])
        qty_equal = view(xs, ["amount"]) == view(ys, ["amount"])
        provider_equal = view(xs, ["provider"]) == view(ys, ["provider"])
        physical = view(xs, ["amount", "provider", "formula"]) != view(ys, ["amount", "provider", "formula"])
        labels = a["text_hash"] != b["text_hash"]
        status = (
            "interface"
            if not ports_equal
            else "amount_and_provider"
            if not qty_equal and not provider_equal
            else "provider"
            if not provider_equal
            else "amount"
            if not qty_equal
            else "formula_or_joint_change"
            if physical
            else "text_change_detected"
            if labels
            else "no_detected_change"
        )
        left, right = unique(xs), unique(ys)
        sampled = []
        for sig in sorted(left.keys() & right.keys(), key=str):
            e, g = left[sig], right[sig]
            if not (e["input"] or e["provider"] or g["provider"]):
                continue
            if e["provider"] == g["provider"] and amount(e) == amount(g) and e["formula"] == g["formula"]:
                continue
            sample = dict(
                process=k,
                flow=e["flow"],
                unit=e["unit_name"],
                prior=e["provider"],
                current=g["provider"],
                before_amount=e["amount"],
                after_amount=g["amount"],
                was_library=e["provider"] in bg,
                amount_changed=amount(e) != amount(g),
                provider_changed=e["provider"] != g["provider"],
                before_exchange=e["exchange_id"],
                after_exchange=g["exchange_id"],
            )
            sampled.append(sample)
            consumers.append(sample)
        summary.append(
            dict(
                entry,
                status=status,
                changed_port_signature=not ports_equal,
                physical=physical,
                text_changed=labels,
                paired_inputs_changed=len(sampled),
                changed_providers=sum(s["provider_changed"] for s in sampled),
                old_ports_repeated=len(xs) - len(left),
                new_ports_repeated=len(ys) - len(right),
            )
        )
    save(out / "process_diff.csv", summary, fields=list(dict.fromkeys(k for row in summary for k in row)))
    save(out / "selected_inputs.csv", consumers)
    # The log describes a subset. Never use its row count as the number of tasks.
    z = dict(
        before_total=len(before),
        after_total=len(after),
        before_external_library=len(bg),
        after_external_library=len(after) - len(new),
        before_native=len(old),
        after_native=len(new),
        matched=len(shared),
        native_removed=len(old - new),
        native_added=len(new - old),
        class_counts=dict(Counter(r["status"] for r in summary)),
        matched_physical_change=sum(bool(t.get("physical")) for t in summary),
        changed_with_known_consumer=sum(bool(t.get("physical") and t["old_consumers"]) for t in summary),
        input_pairs_changed=len(consumers),
        changed_provider=sum(x["provider_changed"] for x in consumers),
        logged_process_ids=len(change),
        matched_log=len(set(change) & shared),
        logged_observable_change=sum(bool(t.get("physical") and t["change_log_rows"]) for t in summary),
        input_sha256=document_sha256(log),
        measured_fields=[
            "flow_uuid",
            "unit_uuid",
            "direction",
            "reference",
            "avoided",
            "flow_type",
            "resulting_amount",
            "default_provider_uuid",
            "formula",
        ],
        caveat="Changed ports may be intentional. Inspect combined releases, missing libraries, modeling assumptions and provider scope separately.",
    )
    dump(out / "audit.json", z)
    return z, summary, consumers, change


def extract_joint(db, records, key):
    """Project only an allocation matrix, its participating ports and immediate consumers."""
    doc = records[key]
    (method,) = query(db, "select default_allocation_method from tbl_processes where ref_id='" + key + "'")
    if method[0] != "CAUSAL":
        raise ValueError("Select an exchange-specific allocation system")
    rows = list(
        query(
            db,
            """SELECT product.ref_id, burden.ref_id, a.value, a.formula
       FROM tbl_allocation_factors a JOIN tbl_processes p ON p.id=a.f_process
       JOIN tbl_flows product ON product.id=a.f_product JOIN tbl_exchanges e ON e.id=a.f_exchange
       JOIN tbl_flows burden ON burden.id=e.f_flow WHERE a.allocation_type='CAUSAL'
       AND p.ref_id='"""
            + key
            + "' ORDER BY product.ref_id,burden.ref_id",
        )
    )
    if any(f for _, _, _, f in rows):
        raise ValueError("Allocation formulas require separate evaluation")
    units = {
        uid: (group, scale)
        for uid, group, scale in query(
            db,
            "select u.ref_id,g.ref_id,u.conversion_factor from tbl_units u join tbl_unit_groups g on g.id=u.f_unit_group",
        )
    }

    def describe(e):
        group, factor = units[e["unit"]]
        return {
            k: e[k]
            for k in (
                "flow",
                "input",
                "unit",
                "unit_name",
                "amount",
                "provider",
                "reference",
                "exchange_id",
                "name",
                "kind",
                "avoided",
            )
        } | {"group": group, "scale": factor}

    return {
        "process": key,
        "version": doc["version"],
        "method": method[0],
        "exchanges": [describe(e) for e in sorted(doc["ports"], key=lambda e: e["flow"])],
        "shares": [
            {"product": product, "burden": burden, "value": value} for product, burden, value, _ in rows
        ],
        "buyers": [
            dict(describe(e), consumer=buyer)
            for buyer in sorted(records)
            for e in records[buyer]["ports"]
            if e["input"] and e["provider"] == key
        ],
    }


def events(before, after, summary, log, out):
    """One release can cause many correlated edits. Expose them for inspection, not as IID cases."""
    rows = []
    for t in summary:
        k = t["uuid"]
        if not t.get("physical"):
            continue
        desc = " | ".join(s for _, _, s in log.get(k, []))
        if not desc:
            family = "provider_migration_inferred" if t["changed_providers"] else "unattributed"
        elif "nonroad" in desc.lower():
            family = "nonroad"
        elif "allocation" in desc.lower():
            family = "allocation"
        elif "biogenic" in desc.lower():
            family = "biogenic"
        elif "ng supply" in desc.lower():
            family = "gas_supply"
        elif "at pump" in desc.lower():
            family = "fuel_boundary"
        elif "mixer" in desc.lower():
            family = "stationary_mixer"
        else:
            family = "other"
        rows.append(
            dict(
                uuid=k,
                mechanism=family,
                log_rows=t["change_log_rows"],
                kind=t["status"],
                use_count=t["old_consumers"],
                source_cluster="USLCI-2026Q3",
                release="hold",
            )
        )
    save(out / "mechanisms.csv", rows)
    considered = []
    for name in sorted({x["mechanism"] for x in rows}):
        proposals = [x for x in rows if x["mechanism"] == name]
        with_users = [r for r in proposals if r["use_count"]]
        if not with_users:
            continue
        item = max(with_users, key=lambda r: (r["use_count"], r["uuid"]))
        k = item["uuid"]
        entry = dict(
            item,
            related_processes=len(proposals),
            old_version=before[k]["version"],
            new_version=after[k]["version"],
            known_events=[x[0] for x in log.get(k, ())],
        )

        def package(db):
            def sig(row):
                return (str(signature(row)), row["exchange_id"] or "")

            return {
                "ports": sorted(db[k]["ports"], key=sig),
                "users": [
                    dict(consumer=owner, flow=e["flow"], amount=e["amount"], unit=e["unit_name"])
                    for owner in sorted(db)
                    for e in db[owner]["ports"]
                    if e["provider"] == k and e["input"]
                ],
            }

        entry.update(before=package(before), after=package(after))
        considered.append(entry)
    lines(out / "event_candidates.internal.jsonl", considered)


def run(src, out, jars, jvm):
    import jpype

    for name, expected in JARS.items():
        if document_sha256(jars / name) != expected:
            raise ValueError(f"Unverified Derby binary {name}")
    originals = {p: document_sha256(src / p) for p in FILES}
    with tempfile.TemporaryDirectory(prefix="lci_derby_read_") as temp:
        tmp = Path(temp)
        jpype.startJVM(
            str(jvm),
            "-Dderby.system.home=" + str(tmp),
            "-Dderby.stream.error.file=" + str(tmp / "reader.log"),
            classpath=[str(jars / k) for k in JARS],
            convertStrings=True,
        )
        versions = []
        joint = []
        for f in FILES:
            db = connect(src / f, tmp)
            try:
                versions.append(load_db(db))
                joint.append(extract_joint(db, versions[-1], "4c476cdb-8857-4ad5-9a02-bf4d9905e4bc"))
            finally:
                db.close()
        stats, summary, edges, log = audit_pair(*versions, src / "change-log.md", out)
        events(*versions, summary, log, out)
        dump(out / "joint_reference.internal.json", dict(before=joint[0], after=joint[1]))
    if originals != {p: document_sha256(src / p) for p in FILES}:
        raise ValueError("Input modification")
    dump(out / "sources.json", {"hashes": originals, "jar_sha256": JARS, "verified_read_only": True})
    print(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("src", "out", "jars", "jvm"):
        p.add_argument("--" + k, type=Path, required=True)
    run(**vars(p.parse_args()))
