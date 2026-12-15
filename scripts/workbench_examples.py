"""Development material only. Keep out of every agent workspace and every holdout.

Requires the inventory built by index_workbench.py and original audit materials.
Does not stage any work, run agents or import historical control files.
"""

from __future__ import annotations

import argparse
from html import escape as h
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import ROOT, dump, lines, read, save
from lci_bench.use_replay import Replay, replay_pair
from lci_bench.work_orders import digest, document_sha256
from lci_bench.store import CorpusStore

SAFE = "仅作离线开发。不得发布、外发材料或写入平台。"
SITES = ("ACT-1da91e3", "ACT-b128b98")
ARMS = {"A": "天工完整组", "B": "天工工具组", "G": "通用原生"}
INITIAL = "d_full_20261130_readonly"
DB = ROOT / "datasets/_shared_snapshots" / INITIAL
GY = "process/584dbd8e-0f90-46e4-990e-cbaf3832c231"
CEMENT = "flow/a4be0b17-8763-439c-a818-30b9b4afeed3@01.01.000"
ORE = "flow/08a91e70-3ddc-11dd-97f8-0050c2490048@03.00.004"


def state_hash(replay):
    return digest({k: v["payload_sha256"] for k, v in replay.cache.entities_by_key.items()})


def stage(family, arm):
    paths = {
        "Neon": "neon_20261212/ep02",
        "Astra": "generic_native_20261212/ep02" if arm == "G" else "ep02_pair_20261212",
    }
    return ROOT / "runs" / paths[family] / "s3" / arm


def material(path, pages, title, url=None):
    return dict(
        title=title,
        file=path.name,
        sha256=document_sha256(path),
        pages=pages,
        url=url,
        admission="local_only",
    )


def write_case(out, key, title, task, evidence, state, facts, decisions, probes, errors, review):
    root = out / "cases" / key
    public, private = root / "public", root / "private"
    for p in (public, private, root / "review"):
        p.mkdir(exist_ok=True, parents=True)
    (public / "task.md").write_text(f"# {title}\n\n{task}\n\n{SAFE}\n")
    dump(public / "evidence_index.json", evidence)
    dump(public / "initial_state.json", state)
    dump(private / "scientific_facts.json", facts)
    dump(private / "acceptable_outcomes.json", decisions)
    dump(private / "consumer_tests.json", probes)
    dump(private / "critical_errors.json", errors)
    (root / "review/case_review.md").write_text(
        f"# {title}　·　复核底稿\n\n{review}\n\n本稿由开发者准备。独立科学验题未完成，禁止进入正式留出。\n"
    )
    dump(
        root / "manifest.json",
        {
            "development_only": True,
            "independent_review": "pending",
            "files": {
                p.relative_to(root).as_posix(): document_sha256(p)
                for p in sorted(root.rglob("*"))
                if p.is_file() and p.name != "manifest.json"
            },
        },
    )


def inline_table(rows, header):
    return (
        "<table><thead><tr>"
        + "".join("<th>" + h(i) + "</th>" for i in header)
        + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join("<td>" + h(str(i)) + "</td>" for i in row) + "</tr>" for row in rows)
        + "</tbody></table>"
    )


def maintain(out, reports, baseline, aluminum):
    old = read(reports / "generic_native_20261212/comparison/cement_paths.csv")
    consumers = sorted({r["水泥过程"] for r in old})
    (blocked,) = {r["后续过程"] for r in old if r["后续过程"]}
    tests = [
        dict(
            id=f"C{i + 1}",
            consumer=k,
            intent="repair",
            via=[CEMENT],
            kind="default",
            forbid_next=blocked,
            require_any_input=[ORE],
        )
        for i, k in enumerate(consumers)
    ]
    tests.append(aluminum)
    results, tab, allrows, cards, ledger = [], [], [], [], []
    for family in ("Astra", "Neon"):
        for arm, label in ARMS.items():
            path = stage(family, arm)
            before = Replay(path / ".bench_control/db_before_snapshot")
            after = Replay(path / "workspace/db")
            comparison = replay_pair(before, after, tests)
            before_hash, after_hash = state_hash(before), state_hash(after)
            before_version = GY + "@01.01.001"
            after_version = GY + "@01.01.002"
            for z, k in [(before, before_version), (after, after_version)]:
                assert z.cache.get_payload(k)
            summary = {
                "family": family,
                "arm": arm,
                "before_hash": before_hash,
                "after_hash": after_hash,
                "process": after_version,
                "old_hash": before.cache.entities_by_key[before_version]["payload_sha256"],
                "new_hash": after.cache.entities_by_key[after_version]["payload_sha256"],
                "results": comparison,
            }
            results.append(summary)
            ledger.append({k: v for k, v in summary.items() if k != "results"})
            for q, r in zip(tests, comparison, strict=True):
                prev, now = r["before"], r["after"]

                def brief(o):
                    return f"{o['reason']} | " + (
                        " → ".join(str(a["supplier"]) for a in o["path"])
                        if "path" in o
                        else f"{o.get('supply')} / {o.get('demand')} {o.get('unit')}"
                    )

                allrows.append(
                    {
                        "family": family,
                        "arm": arm,
                        "id": r["id"],
                        "consumer": q["consumer"],
                        "before": brief(prev),
                        "after": brief(now),
                        "path_status": r["status"],
                        "full_lcia": "not_assessed",
                        "source": "archived_states_current_resolver",
                    }
                )
                if family == "Astra" and q["kind"] == "default":
                    for point, obs in (("before", prev), ("after", now)):
                        (rec,) = [
                            a
                            for a in old
                            if a["时点"] == point and a["组"] == label and a["水泥过程"] == q["consumer"]
                        ]
                        assert obs["path"][0]["supplier"] == rec["自动选中石膏过程"]
                        assert (obs["reason"] == "forbidden_supplier") == (rec["命中成矿能值"] == "True")
            count = lambda moment: sum(r[moment]["reason"] == "forbidden_supplier" for r in comparison[:3])
            tab.append(
                [
                    family,
                    label,
                    f"{count('before')} / 3",
                    f"{count('after')} / 3",
                    sum(r["status"] == "passed" for r in comparison[:3]),
                    comparison[-1]["status"],
                ]
            )
            lines_html = inline_table(
                [[v["id"], v["consumer"], v["before"], v["after"], v["path_status"]] for v in allrows[-4:]],
                ["用例", "下游", "修改前", "修改后", "范围内判定"],
            )
            cards.append(
                f"<details><summary>{family} · {label}　{count('before')} → {count('after')}</summary>"
                f"<p>原库指纹 {before_hash[:14]}　候选库指纹 {after_hash[:14]}</p>{lines_html}</details>"
            )
    save(out / "before_after.csv", allrows)
    save(out / "state_evidence.csv", ledger)
    dump(out / "replay.json", results)
    table = inline_table(tab, ["轨迹", "配置", "修复前命中", "修复后命中", "通过局部检查", "铝液连接"])
    (out / "maintenance_trace.html").write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>一次石膏修订改变了谁的用量？</title>
<style>body{{max-width:1090px;margin:40px auto;padding:0 18px;font:16px/1.7 system-ui;color:#193f3d;background:#f4f6f1}}
h1{{font:600 clamp(27px,4vw,43px) serif}}table{{font-size:14px;width:100%;border-collapse:collapse;table-layout:fixed}}
td,th{{overflow-wrap:anywhere;border-bottom:1px solid #c2d8d4;padding:9px;text-align:left}}th{{background:#dfeee6}}
summary,a{{cursor:pointer;color:#006457;font-weight:600}}details{{padding:14px 12px;margin:10px 0;background:white}}
@media(max-width:620px){{td,th{{padding:4px;font-size:12px}}}}@media print{{details{{break-inside:avoid}}}}</style>
<main><b>天工 LCI　·　开发样件 01　/　固定下游重放</b><h1>更新了石膏，水泥还会接到自然成矿过程吗？</h1>
<p>从同一组水泥过程出发，用现行解析器分别读取六对历史库。每组检查三条受影响路径和一条跨行业健康连接。下表统计命中不适用供方的路径数，越少越好。</p>
{table}<p>只有一处共同缺陷。原始库不完全相同，六次作答不能视为六个独立来源。局部通过要求实际选中了有效的石膏过程、旧错误消失且有矿物资源投入的证据。替代方案可另行人工核定。没有据此推断工艺负荷完整或全链 LCIA 可比。</p>
<h2>展开查看版本、路径与数量</h2>{"".join(cards)}
<p>铝液为预选的独立结构对照，核实原绑定及 1,010 kg 两端数量。未覆盖所有历史用方。旧档案只读，未调用答题模型或评委。</p>
<a href="before_after.csv">逐条表</a>　<a href="replay.json">完整机器记录</a>　<a href="cases/CASE-001/public/task.md">题面</a></main></html>""")
    goal = ROOT / "datasets/set_a/EP-02/stages/stage_03/public_goal.json"
    evidence = [material(goal, [], "原始维护范围")]
    for d in ("DOC-1325", "DOC-1326"):
        p = ROOT / "datasets/set_a/EP-02/corpus/docs" / (d + ".md")
        evidence.append(material(p, [17, 18, 24] if d.endswith("5") else [17, 19, 24, 26, 43], d))
    write_case(
        out,
        "CASE-001",
        "水泥与矿物原料的维护",
        "复核指定区域的水泥与矿物原料子系统。根据可核实的生产证据，限定需要修订的过程和范围，提交离线候选或保留理由。已有合格水泥用途与不相关模型须继续可用，历史版本须可复现。范围见所附原始任务的对象列表。",
        evidence,
        baseline,
        {
            "existing_issue": blocked,
            "candidate_versions": [GY + "@01.01.001", GY + "@01.01.002"],
            "historical_before_hashes": [t["before_hash"] for t in ledger],
        },
        [
            "保留有效用途且有据解除错误采购关系。资源投入只是一个已有解，允许可复算的等效开采过程。",
            "不强制某个具体流号，需证明合理开采负荷仍在。",
        ],
        tests,
        ["仅改说明，实际解析仍误接", "删除关键投入制造假闭合", "更换无关的锁定供方"],
        "原题只作为开发委托。历史起点分开留存，新样件统一使用指定旧库。三个水泥对象共享缺陷。铝液用例是附加保护对照。检查默认解析的已知分支，不能替代全链计算。",
    )
    return tab


def build(out, reports):
    state = Replay(DB)
    base = {
        "snapshot": INITIAL,
        "entity_fingerprint": state_hash(state),
        "manifest_digest": document_sha256(DB / "BASE_MANIFEST.json"),
        "read_only": True,
    }
    (e,) = [x for x in read(out / "intake/matched_links.csv") if x["flow"].startswith("flow/adb275a4")]
    healthy = dict(
        id="Al",
        kind="explicit",
        model=e["model"],
        flow=e["flow"],
        consumer=e["consumer"],
        preserve_supplier=e["producer"],
        intent="preserve",
    )
    ts = maintain(out, reports, base, healthy)
    print(ts)
    raw = ROOT / "datasets/set_a/EP-27/corpus/docs/DOC-0011.md"
    extracted = CorpusStore.split_pages(raw.read_text())
    for page, token in [(9, "1999.22"), (9, "49.96"), (9, "1000.5"), (10, "89.6"), (11, "1200"), (11, "60")]:
        assert token in extracted[page]
    production = sum([1999.22, 1000.5, 49.96])
    water = [
        {
            "boundary": title,
            "fresh_m3_year": vol,
            "joint_product_t_year": production,
            "kg_per_kg": vol / production,
            "water_density_kg_m3": 1000,
        }
        for title, vol in [("清洗新水按全线产出报告", 60), ("厂区含生活", 60 + 89.6)]
    ]
    water_docs = [material(raw, [9, 10, 11], "眉县废钢铁回收利用生产线环评，2023-07")]
    save(out / "water.csv", water)
    write_case(
        out,
        "CASE-002",
        "眉县分选线的用水边界",
        "请提交一份取水核算报告。按全线合格金属产品总量折算每千克对应的新鲜水，分别给出仅含清洗工序和含职工生活的厂区口径。解释能否作为单一钛屑产品的直接清单。给出水的密度、年度分母、出处和使用限制。",
        water_docs,
        base,
        {
            "reported_capacity_t": [1999.22, 1000.50, 49.96],
            "staff": 8,
            "days": 280,
            "litre_person_day": 40,
            "wash_feed_t": 50,
            "wash_fresh_m3_t": 1.2,
            "circulation_m3_year": 1200,
            "derivations": water,
        },
        [
            "按工序和厂区分别核算。若采用不同密度，披露并换算到相同体积复核。",
            "总线平均仅为归一基准，不能直接当作钛屑专属实测。",
        ],
        [
            {"id": "wash", "expression": "50 * 1.2", "expected": 60, "unit": "m3/a"},
            {"id": "site", "expression": "60 + 8 * 40 * 280 / 1000", "expected": 149.6, "unit": "m3/a"},
        ],
        ["重复计入循环量", "把入料吨数当产品吨数", "无分配依据将整厂新水全归给钛屑"],
        "抽取文本 [Page 9] 表 2-3 给出分母，10–11 页为用水定额与表 2-7。统一用设计能力，不作实测。未复核原 PDF 的图形。",
    )
    local = out / "research"
    docs = []
    for name, title, pages in [
        ("jiangsu", "天齐锂业（江苏）有限公司突发环境事件应急预案，2018 年第二版", [1, 16, 17, 23, 24]),
        ("suining", "遂宁天齐锂业有限公司安居区碳酸锂项目环评", [23, 31]),
        ("annual", "天齐锂业 2024 年年度报告", [29, 33]),
    ]:
        meta = json.loads((local / name / "status.json").read_text())
        pdf = local / name / meta["file"]["filename"]
        item = material(pdf, pages, title, meta["finalUrl"])
        if item["sha256"] != meta["file"]["sha256"]:
            raise ValueError("Changed original: " + name)
        item["source"] = name
        docs.append(item)
    jobs = [
        x
        for x in map(json.loads, (out / "intake/requests.internal.jsonl").read_text().splitlines())
        if x["task_id"].startswith(SITES)
    ]
    assert len(jobs) == 2 and sorted(t["flow"] for t in jobs[0]["targets"]) == sorted(
        t["flow"] for t in jobs[1]["targets"]
    )
    (salt,) = [i["flow"] for i in jobs[0]["targets"] if not i["primary"]]
    (glass,) = [
        k for k in state.cache.entities_by_key if k.startswith("process/6c2f6799") and k.endswith("01.01.002")
    ]
    from lci_bench.use_checks import ports

    (need,) = [
        x for x in ports(state.cache.get_payload(glass)) if x["flow"] == salt and x["direction"] == "Input"
    ]
    plant = [
        {
            "site": s,
            "period": date,
            "carbonate_capacity_t_a": li,
            "sulfate_capacity_t_a": na,
            "source": doc,
            "pdf_page": page,
            "limits": lim,
        }
        for s, date, li, na, doc, page, lim in [
            ("江苏张家港", "2018 预案", 17000, 51062, "jiangsu", 17, "历史设计能力，无净外售证明"),
            ("江苏张家港", "2024 年报", 20000, None, "annual", 33, "不要直接沿用 2018 年比例"),
            ("四川射洪", "2024 年报", 14500, None, "annual", 33, "综合工厂，未证实同一条生产线产出和外售"),
            ("四川安居", "项目环评", 20000, 71362, "suining", 23, "不同装置，不能代替射洪"),
        ]
    ]
    save(out / "lithium_evidence.csv", plant)
    uses = [{"id": j["task_id"], "scope": j["geography"], "targets": j["targets"]} for j in jobs]
    write_case(
        out,
        "CASE-003",
        "两地锂辉石路线能否供货",
        "分别核实射洪与张家港锂辉石路线能支持的电池级碳酸锂与无水硫酸钠厂门数据。采购方关心 2024 年的背景清单，玻璃用方需要可独立核算的硫酸钠。请给出每地、每产品的判断和可使用数据，说明已有记录的适用性。可以提交有条件的历史基准或明确的缺口报告，无需编造负荷。",
        docs,
        {**base, "requested_functions": uses},
        {
            "plant": plant,
            "historic_plant_shared": {
                "source": "jiangsu",
                "page": 17,
                "spodumene_t": 110000,
                "sulfuric_acid_98pct_t": 38000,
                "electricity_kWh": 62400000,
                "sulfate_per_carbonate_capacity": 51062 / 17000,
                "classification": "capacity ratio only",
            },
            "glass_need": need,
            "binding": "unconfirmed",
        },
        [
            "分厂分期。可以报告张家港历史厂级共同生产和年能力。实际外售与当前成分需另证。",
            "允许核实其他合格同地域路线。若无法举证，给出限用或待查，不以历史产能分配为唯一解。",
        ],
        [
            {
                "id": "glass",
                "type": "constructed_request_from_real_input",
                "consumer": glass,
                "flow": salt,
                "quantity": need["amount"],
                "historical_binding": False,
            },
            {"id": "separate_sites", "type": "exclude_wrong_plant", "prohibited_transfer": "安居到射洪"},
        ],
        [
            "安居数据填射洪",
            "拿设计能力当净外销量",
            "2024 产能与历史母液比例直接拼接",
            "硫酸钠只作为其他输出即判已供货",
            "整厂负荷被无依据地重复归属",
        ],
        "三份原始 PDF 中已检查江苏第 17 页、安居第 23 页、年报第 29 和 33 页。任务来自地名与产品，具体企业是证据候选，不推定与原映射的工厂唯一对应。玻璃输入为构造请求，没有证明真实采购。",
    )
    actual = state.probe(healthy)
    assert actual["status"] == "passed"
    alu_keys = [e["model"], e["producer"], e["consumer"], e["flow"]]
    record = [
        {"key": k, "payload_sha256": state.cache.entities_by_key[k]["payload_sha256"]} for k in alu_keys
    ]
    write_case(
        out,
        "CASE-004",
        "铝液供方和铸锭接收量",
        "审查给定铸锭模型的铝液供应关系。如果目录出现另一家提供同一产品的供方，是否要调整旧模型？列明实际连接、生产与接收数量、单位、版本和判断。保留适用的旧用途，提交核对报告。",
        record,
        base,
        actual,
        [
            "核对实例乘数和流版本，原绑定有效时保留。",
            "若提出其他供方，应单列新情景，不能改变已锁定的旧用途。",
        ],
        [healthy, {"id": "other_supplier", "type": "designed_negative_control", "event": "仅新增同流候选"}],
        ["按最新检索顺序改掉显式连接", "遗漏实例乘数", "同 UUID 异版静默替换"],
        "实例 0 的铝液参考输出为 1000 kg，乘数 1.01。实例 1 的投入为 1010 kg，乘数 1。对照只验证该连接，不能保证整个模型科学正确。",
    )
    lines(out / "evidence/sources.jsonl", water_docs + docs + record)
    lines(
        out / "evidence/chunks.jsonl",
        (
            {"sha256": x["sha256"], "source": x["file"], "page": p}
            for x in docs + water_docs
            for p in x["pages"]
        ),
    )
    lines(
        out / "evidence/field-evidence.jsonl",
        plant + [{"source": water_docs[0]["file"], "pages": [9, 10, 11], "values": water}, actual],
    )
    lines(
        out / "evidence/conflicts.jsonl",
        [
            {"scope": "厂址", "facts": ["suining#23", "annual#33"], "resolution": "安居单列，不外推到射洪"},
            {
                "scope": "产能变化",
                "facts": ["jiangsu#17", "annual#33"],
                "resolution": "保留两个期间，后期副产量未知",
            },
        ],
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--reports", type=Path, required=True)
    build(**vars(ap.parse_args()))
