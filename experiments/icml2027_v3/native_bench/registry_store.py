"""Local immutable-version registry and deterministic candidate merger."""

import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


def canonical(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(record):
    return sha256(canonical(record).encode()).hexdigest()


class Registry:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("begin immediate")
            db.execute("create table if not exists assets (key text, version text, body text, primary key (key,version))")
            db.execute("create table if not exists pins (consumer text, key text, version text, primary key (consumer,key))")
            yield db

    @staticmethod
    def _lookup(db, key, version):
        row = db.execute("select body from assets where key=? and version=?", (key, version)).fetchone()
        return None if row is None else json.loads(row[0])

    def lookup(self, key, version):
        with self.transaction() as db:
            return self._lookup(db, key, version)

    def check_conflict(self, key, version, record):
        previous = self.lookup(key, version)
        return previous is not None and canonical(previous) != canonical(record)

    def register(self, key, version, record):
        with self.transaction() as db:
            previous = self._lookup(db, key, version)
            if previous is not None and canonical(previous) != canonical(record):
                raise ValueError(f"Conflicting immutable version {key}/{version}")
            db.execute("insert or ignore into assets values (?, ?, ?)", (key, version, canonical(record)))
        return digest(record)

    def pin_version(self, consumer, key, version):
        with self.transaction() as db:
            if self._lookup(db, key, version) is None:
                raise ValueError(f"Unregistered version {key}/{version}")
            prior = db.execute("select version from pins where consumer=? and key=?", (consumer, key)).fetchone()
            if prior is not None and prior[0] != version:
                raise ValueError(f"Consumer {consumer} is already pinned to {key}/{prior[0]}")
            db.execute("insert or ignore into pins values (?, ?, ?)", (consumer, key, version))
        return {"consumer": consumer, "key": key, "version": version}

    def manifest(self):
        with self.transaction() as db:
            versions = [{"key": k, "version": v, "sha256": digest(json.loads(body))}
                        for k, v, body in db.execute("select key,version,body from assets order by key,version")]
            pins = [{"consumer": c, "key": k, "version": v}
                    for c, k, v in db.execute("select consumer,key,version from pins order by consumer,key")]
        return {"versions": versions, "pins": pins}


def mechanical_union(proposals):
    """Assemble local fragments without coordinating or deduplicating supplier records."""
    merged = {section: {} for section in ("nodes", "deliverables", "boundaries", "cycles")}
    conflicts = []
    for label, proposal in sorted(proposals.items()):
        proposed = proposal.get("nodes", {})
        occupied = set(merged["nodes"]) | set(proposed)
        aliases = {}

        def rewrite(record):
            return dict(record, inputs={aliases.get(p, p): q for p, q in record.get("inputs", {}).items()})

        # Renaming a child can turn an otherwise identical parent into a collision.
        while True:
            clashes = [node_id for node_id, record in sorted(proposed.items())
                       if node_id in merged["nodes"] and node_id not in aliases
                       and merged["nodes"][node_id] != rewrite(record)]
            if not clashes:
                break
            for node_id in clashes:
                suffix = digest([label, node_id, proposed[node_id]])[:12]
                new_id = f"{node_id}-{suffix}"
                while new_id in occupied:
                    new_id += "-1"
                aliases[node_id] = new_id
                occupied.add(new_id)
                conflicts.append({"section": "nodes", "key": node_id, "renamed_as": new_id, "candidate": label})
        for section in merged:
            for key, record in sorted(proposal.get(section, {}).items()):
                if section == "nodes":
                    record = rewrite(record)
                    key = aliases.get(key, key)
                elif section == "deliverables":
                    record = aliases.get(record, record)
                if key in merged[section] and merged[section][key] != record:
                    conflicts.append({"section": section, "key": key, "candidate": label, "alternative": record})
                else:
                    merged[section][key] = record
    return merged, conflicts


def merge(proposals, *, preserved_ids=()):
    """Merge exact semantic records and preserve conflicts for adjudication."""
    merged, conflicts = mechanical_union(proposals)
    # Canonicalize identical suppliers to a stable ID only after references are merged.
    signatures, aliases = {}, {}
    preserved_ids = set(preserved_ids)
    for key, body in sorted(merged["nodes"].items(), key=lambda item: (item[0] not in preserved_ids, item[0])):
        signature = digest(body)
        if key not in preserved_ids and signature in signatures:
            aliases[key] = signatures[signature]
        else:
            signatures.setdefault(signature, key)
    for key in aliases:
        del merged["nodes"][key]
    for body in merged["nodes"].values():
        edges = {}
        for key, value in body["inputs"].items():
            target = aliases.get(key, key)
            # Distinct parallel quantities require explicit reconciliation.
            if target in edges:
                conflicts.append({"section": "inputs", "key": target, "alternative": value})
            else:
                edges[target] = value
        body["inputs"] = edges
        lineage = body.get("supersedes")
        if isinstance(lineage, str):
            body["supersedes"] = aliases.get(lineage, lineage)
        elif isinstance(lineage, list):
            body["supersedes"] = sorted({aliases.get(p, p) for p in lineage})
    merged["deliverables"] = {k: aliases.get(v, v) for k, v in merged["deliverables"].items()}
    return merged, conflicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("operation", choices=("lookup", "register", "check_conflict", "pin_version"))
    parser.add_argument("key")
    parser.add_argument("version")
    parser.add_argument("--record", type=Path)
    parser.add_argument("--consumer")
    args = parser.parse_args()
    registry = Registry(args.db)
    kwargs = {}
    if args.operation in {"register", "check_conflict"}:
        if args.record is None:
            parser.error("--record is required")
        kwargs["record"] = json.loads(args.record.read_bytes())
    if args.operation == "pin_version":
        if not args.consumer:
            parser.error("--consumer is required")
        kwargs["consumer"] = args.consumer
    print(canonical(getattr(registry, args.operation)(args.key, args.version, **kwargs)))


if __name__ == "__main__":
    main()
