"""Independent arithmetic and representation checks on a published openLCA change."""

from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import dump, save
from scripts.workbench_examples import write_case
from lci_bench.allocated_delivery import allocate, compare_split
from lci_bench.work_orders import digest, document_sha256


def check(out):
    path = out / "intake/uslci"
    raw = json.loads((path / "joint_reference.internal.json").read_text())
    old, updated = raw["before"], raw["after"]
    before, after = allocate(old), allocate(updated)
    assert [before["status"], after["status"]] == ["imbalance", "balanced"]
    assert before["uses"] == after["uses"] and len(after["uses"]) == 3
    assert len({x["product"] for x in after["allocations"]}) == 8
    assert sum(not r["reference"] for r in after["uses"]) == 1
    same = deepcopy(after["allocations"])
    for x in same:
        x["assigned"] = str(Decimal(x["assigned"]) / 1000)
        x["output_amount"] = str(Decimal(x["output_amount"]) / 1000)
    copied = deepcopy(same)
    for x in copied:
        x["assigned"] = str(
            next(Decimal(t["total"]) / 1000 for t in after["balances"] if t["burden"] == x["burden"])
        )
    corrupted = deepcopy(updated)
    corrupted["buyers"][0]["provider"] = ""
    evidence = deepcopy(updated)
    evidence["shares"].pop()
    swapped = deepcopy(same)
    swapped[0]["assigned"], swapped[1]["assigned"] = swapped[1]["assigned"], swapped[0]["assigned"]
    tests = [
        ("actual_old", before["status"], "imbalance", "observed"),
        ("actual_revision", after["status"], "balanced", "observed"),
        (
            "all_buyers_preserved",
            "same" if before["uses"] == after["uses"] else "different",
            "same",
            "observed",
        ),
        ("equivalent_split", compare_split(after, same)["status"], "equivalent", "constructed"),
        ("duplicate_entire_batch", compare_split(after, copied)["status"], "failed", "constructed"),
        ("same_total_wrong_shares", compare_split(after, swapped)["status"], "failed", "constructed"),
        ("missing_buyer_link", allocate(corrupted)["status"], "unverified", "constructed"),
        ("no_allocation_evidence", allocate(evidence)["status"], "unverified", "constructed"),
    ]
    results = [dict(test=k, actual=x, expected=y, source=s, passes=x == y) for k, x, y, s in tests]
    assert all(t["passes"] for t in results)
    sources = out / "sources/USLCI"
    prev, nxt = sorted(sources.glob("*.zolca"))
    public = [
        dict(
            file=prev.name,
            sha256=document_sha256(prev),
            url="https://www.lcacommons.gov/uslci-quarterly-release-summer-2026-update",
            scope="仅旧版，按本项目准入规则另行制作授权视图",
        )
    ]
    diff = []
    for x, y in zip(before["allocations"], after["allocations"], strict=True):
        assert (x["product"], x["burden"]) == (y["product"], y["burden"])
        diff.append(
            dict(
                product=x["product"],
                burden=x["burden"],
                initial=x["weight"],
                final=y["weight"],
                old_assignment=x["assigned"],
                new_assignment=y["assigned"],
                unit=y["unit"],
                changed_provider=x["provider"] != y["provider"],
                changed_share=x["weight"] != y["weight"],
            )
        )
    payload = dict(
        before=before,
        after=after,
        source_update_sha256=document_sha256(nxt),
        log_sha256=document_sha256(sources / "change-log.md"),
        log_line=85,
        update="https://www.lcacommons.gov/uslci-quarterly-release-fall-2026-update",
    )
    write_case(
        out,
        "CASE-005",
        "回收分选过程的分配修订与下游复用",
        "受理一条分选过程的分配复核工单。核查原有多产出数据能否按不同回收品使用，必要时提交最小修订和依据。"
        "保留仍成立的采购与处置关系，选择联合或拆分表示并解释共用负荷的处理。分别报告本次可复算量和仍需调查的用途。"
        "材料仅包含原版本。委托为研究重构，依据来自真实版本变更。",
        public,
        dict(
            source=prev.name,
            process=old["process"],
            version=old["version"],
            initial_projection_sha256=digest(old),
            format="openLCA",
            read_only=True,
        ),
        payload,
        [
            "允许等效的联合或拆分表示。每一种销售用途须有可复算的负荷。",
            "发布版是一个可核对的历史解。其他闭合方案仍需核证分配依据及下游影响。",
        ],
        results,
        [
            "重复分摊整厂负荷",
            "把每个普通输出都当可用供方",
            "漏掉显式购买联产品的用户",
            "把整库上游更换当成局部分配修订的效果",
        ],
        "按产品和负荷 UUID 配对。总量误差容限 1e-6 用于检测可复算差额，不能据此认定科学损害。"
        "电力供方在两版也有变化。三项保持检验只覆盖直接采购和本工序分摊量，未计算上游全链影响。",
    )
    folder = out / "cases/CASE-005"
    dump(folder / "public/observed_batch.json", old)
    dump(folder / "private/known_revision.json", updated)
    save(folder / "private/weights.csv", diff)
    save(
        folder / "private/uses.csv",
        [{**x, "assigned_inputs": json.dumps(x["assigned_inputs"])} for x in after["uses"]],
    )
    save(out / "checks/representation.csv", results)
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
    print(
        len(diff),
        len(results),
        sum(x["changed_provider"] for x in diff),
        sum(x["changed_share"] for x in diff),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    check(parser.parse_args().out)
