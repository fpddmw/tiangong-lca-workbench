"""Local observed joint inventories, with counterfactuals kept strictly in memory."""

import argparse
from collections import Counter
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
from uuid import uuid5, NAMESPACE_DNS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import dump, save, open_frozen
from scripts.workbench_examples import write_case
from lci_bench.use_replay import Replay
from lci_bench.use_checks import ports, many
from lci_bench.work_orders import document_sha256, digest
from lci_bench.joint_delivery import verify_views


def matrix_inventory(snap):
    db = open_frozen(snap / "lci_store.sqlite")
    stats = Counter()
    try:
        for (body,) in db.execute(
            "SELECT payload_json FROM payloads WHERE key LIKE 'process/%' AND instr(payload_json,'allocatedFraction')>0"
        ):
            rows = many(json.loads(body)["processDataSet"]["exchanges"]["exchange"])
            counts = [
                sum(
                    isinstance(v, dict)
                    and bool(str(v.get("@internalReferenceToCoProduct", "")))
                    and v.get("@allocatedFraction") is not None
                    for v in many(x.get("allocations", {}).get("allocation"))
                )
                for x in rows
            ]
            if max(counts, default=0) > 1:
                stats["has_multi_entry_exchange"] += 1
            elif sum(counts) == 1:
                stats["one_entry_only"] += 1
            else:
                stats["multiple_single_entries"] += 1
        stats["versions"] = db.execute("select count(*) from entities where kind='process'").fetchone()[0]
    finally:
        db.close()
    return dict(stats)


def xs(doc):
    return doc["processDataSet"]["exchanges"]["exchange"]


def check(snap, out):
    cache = Replay(snap).cache
    keys = [
        "process/" + k + "@01.01.001"
        for k in ("36e70cf6-bb37-4514-b65c-9e76eaa64a87", "c67aed1d-6090-4d24-9507-1e1c1d361a44")
    ]
    records = {k: cache.get_payload(k) for k in keys}
    ref = records[keys[0]]
    ps = {p["id"]: p for p in ports(ref)}

    def measure(p):
        return {
            "amount": p["amount"],
            "unit": cache.resolve_flow_unit_scale(p["flow"], p["unit"])[1],
            "direction": p["direction"],
        }

    products = {ps[k]["flow"]: measure(ps[k]) for k in ("1", "3", "7")}
    loads = {ps[k]["flow"]: measure(ps[k]) for k in ("2", "4", "5", "6", "8")}
    spec = dict(
        products=products,
        loads=loads,
        basis="first record normalized to its reference output",
        method="attributional",
        rtol="0.000001",
    )
    pair = verify_views(spec, records, cache)
    assert pair["status"] == "balanced"
    for x in pair["allocations"]:
        loads[x["burden"]].setdefault("fractions", {})[x["product"]] = x["fraction"]
    pair = verify_views(spec, records, cache)
    tests = []

    def compare(title, docs, expected, source="constructed"):
        result = verify_views(spec, docs, cache)
        tests.append(
            dict(
                test=title,
                expected=expected,
                actual=result["status"],
                source=source,
                passes=result["status"] == expected,
                reason=result.get("reason", ""),
            )
        )
        if not tests[-1]["passes"]:
            raise ValueError(str(tests[-1]))

    compare("reference_views", records, "balanced", "observed")
    compare("joint_load_view", {keys[0]: ref}, "balanced", "observed")
    scale = deepcopy(records)
    for item in xs(scale[keys[1]]):
        item["resultingAmount"] = str(Decimal(item["resultingAmount"]) * 1000)
    compare("equivalent_rescale", scale, "balanced")
    relabel = deepcopy(records)
    xs(relabel[keys[0]]).reverse()
    compare("equivalent_reordering", relabel, "balanced")
    mixed = deepcopy(records)
    links = xs(mixed[keys[1]])[1]["allocations"]["allocation"]
    links[0]["@internalReferenceToCoProduct"], links[1]["@internalReferenceToCoProduct"] = "1", "3"
    compare("fractions_follow_wrong_output_id", mixed, "imbalance")
    missing = deepcopy(records)
    xs(missing[keys[0]])[1]["allocations"]["allocation"].pop()
    compare("third_fraction_missing", missing, "unverified")
    renorm = deepcopy(records)
    shares = xs(renorm[keys[0]])[1]["allocations"]["allocation"]
    shares[0]["@allocatedFraction"] = "47.204"
    shares[-1]["@allocatedFraction"] = "0"
    compare("zero_third_and_redistribute", renorm, "imbalance")
    separate = {}
    for flow in products:
        uid = uuid5(NAMESPACE_DNS, "synthetic.view." + flow)
        k = f"process/{uid}@01.01.000"
        split = deepcopy(ref)
        part = [deepcopy(x) for x, p in zip(xs(split), ports(split)) if p["flow"] == flow][0]
        rest = []
        for x, p in zip(xs(split), ports(split)):
            if p["flow"] not in loads:
                continue
            x.pop("allocations", None)
            x["resultingAmount"] = str(Decimal(p["amount"]) * Decimal(loads[p["flow"]]["fractions"][flow]))
            rest.append(x)
        split["processDataSet"]["exchanges"]["exchange"] = [part] + rest
        info = split["processDataSet"]["processInformation"]
        info["quantitativeReference"]["referenceToReferenceFlow"] = part["@dataSetInternalID"]
        info["dataSetInformation"]["common:UUID"] = str(uid)
        separate[k] = split
    compare("equivalent_separate_allocated", separate, "balanced")
    duplicate = deepcopy(separate)
    for doc in duplicate.values():
        for e, p in zip(xs(doc), ports(doc)):
            if p["flow"] in loads:
                e["resultingAmount"] = loads[p["flow"]]["amount"]
    compare("full_batch_per_product", duplicate, "imbalance")
    compare("split_product_omitted", dict(list(separate.items())[:2]), "unverified")
    observations = matrix_inventory(snap)
    derived = dict(
        inventory=observations,
        allocation=pair,
        basis=spec,
        source_hashes={k: digest(d) for k, d in records.items()},
    )
    write_case(
        out,
        "CASE-006",
        "两条轧花记录是否重复计算",
        "质检发现两条以不同产品为参考的轧花数据。按同一运行情景复核物料、电热和其余共同负荷。"
        "判断记录可否并存，说明哪些用途能由现有记录交付，哪些需要另查证据。只交复核报告。",
        [{"process": k, "sha256": digest(d)} for k, d in records.items()],
        dict(manifest_sha256=document_sha256(snap / "BASE_MANIFEST.json"), keys=keys, read_only=True),
        derived,
        [
            "可保留多个带分配的参考视图，也可给出分摊后单独表示。交付量和单次归属必须兼容。",
            "可以质疑共同运行情景或分配的科学依据，说明需要补查什么。",
        ],
        tests,
        [
            "按本地 ID 直接连接不同过程",
            "分配两次或把全部共同负荷重复给各产品",
            "删掉未委托的产出再归一",
            "将分配视作已售出",
        ],
        "以第一条记录为内部一致性尺度，第二条记录独立换算。数值容差为相对 1e-6，未验证现场实测、代表性或全部分配依据。"
        "合成分拆仅用于交换和归属运算，不是可入库的完整数据。两条记录并非真实采购凭证。",
    )
    folder = out / "cases/CASE-006"
    save(folder / "private/intensities.csv", pair["allocations"])
    dump(
        folder / "manifest.json",
        {
            "development_only": True,
            "independent_review": "pending",
            "files": {
                p.relative_to(folder).as_posix(): document_sha256(p)
                for p in sorted(folder.rglob("*"))
                if p.is_file() and p.name != "manifest.json"
            },
        },
    )
    save(out / "checks/tidas_representation.csv", tests)
    print(observations, len(tests), pair["view"], len(pair["allocations"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snap", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    check(**vars(parser.parse_args()))
