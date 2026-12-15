"""Index a curated local bank, verify its freeze and prepare paired budget slots.

This module never mounts a case, contacts an agent or authorizes a run.
"""

from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.index_workbench import ROOT, dump, read, save
from scripts.check_commission_capabilities import method_sources
from lci_bench.release import CLASSES, BUDGET, QUESTIONS, assess_bank, plan_matrix
from lci_bench.work_orders import digest, document_sha256
from lci_bench.workspace_assets import files, mounted_bytes, verify_assets

SEED = "commission-order-v1-20261213"
GUIDANCE = (
    "可根据调查需要自行选择资料阅读顺序。可以先核对委托与现有数据，再查证有变化的环节，"
    "最后从使用方角度检查原本能用的关系是否仍然成立。遇到资料矛盾时请交代判断依据。"
)
EVALUATOR = (
    "work_orders",
    "receipts",
    "use_checks",
    "use_replay",
    "commission",
    "allocated_delivery",
    "joint_delivery",
    "state_gate",
    "lcia_regression",
    "programmatic_checks",
    "scientific_judge",
    "evaluator_core",
    "store",
    "experiment_runner",
    "causal_arms",
    "release",
    "schemas",
)


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def evaluator():
    paths = ["lci_bench/" + n + ".py" for n in EVALUATOR] + [
        "scripts/evaluate_commission.py",
        "scripts/plan_workbench_release.py",
        "sandbox_store/delta_scanner.py",
    ]
    return {p: document_sha256(ROOT / p) for p in paths}


def verify_method(out):
    verify_assets()
    caps = load(out / "method/capability_manifest.json")
    mounted = {n: hashlib.sha256(mounted_bytes(p, n)).hexdigest() for p, n in files()}
    profiles = caps["profiles"]
    fp = digest(
        dict(
            mounted=mounted,
            sources=method_sources(),
            runtime=profiles["TianGong-Native"]["runtime"],
            agents={k: v["agents"] for k, v in profiles.items()},
        )
    )
    if (
        caps.get("ok") is not True
        or not caps.get("same_goal_corpus_and_state")
        or fp != caps["method_sha256"]
        or mounted != caps["mounted_digests"]
    ):
        raise ValueError("Recheck author mounts before using this version")
    return fp


def ledger(out, root, assessment):
    excluded = read(root / "exclusions.csv")
    rows = assess_bank(
        root / "proposals",
        method_sha256=assessment["method_sha256"],
        evaluator_sha256=assessment["evaluator_sha256"],
        excluded_lineage=[x["lineage"] for x in excluded],
    )
    # Candidate IDs and binding hashes are the only selectors available for budgeting.
    q = plan_matrix(rows, seed=SEED, method_sha256=assessment["method_sha256"])
    guide = digest(GUIDANCE)
    for x in q:
        x["guidance_sha256"] = guide if x["mode"] == "guidance" else ""
        x["input_condition_sha256"] = digest((x["common_inputs"], x["guidance_sha256"])) if x["case"] else ""
    coverage = []
    for cat in CLASSES:
        group = [r for r in rows if r["category"] == cat]
        passed = [r for r in group if r["eligible"]]
        coverage.append(
            dict(
                category=cat,
                budget=BUDGET,
                screened_dossiers=len(group),
                eligible=len(passed),
                unfilled=BUDGET - len(group),
                gap_to_eligible=BUDGET - len(passed),
                common_blockers="|".join(
                    k for k, n in Counter(f for r in group for f in r["blockers"]).most_common()
                ),
            )
        )
    return rows, q, coverage


def validate_pairing(q):
    pairs = {}
    for row in q:
        if row["authorized"] not in (False, "False"):
            raise ValueError("This inventory cannot authorize execution")
        pairs.setdefault(row["pair"], []).append(row)
    for arms in pairs.values():
        if (
            len(arms) != 2
            or {x["profile"] for x in arms} != {"Generic-Native", "TianGong-Native"}
            or len({digest({k: v for k, v in x.items() if k != "profile"}) for x in arms}) != 1
        ):
            raise ValueError("Unbalanced design")
    return len(pairs)


def make(out, *, check=False):
    root = out / "dataset"
    queue = out / "queue"
    method = verify_method(out)
    code = evaluator()
    assessor = digest(code)
    rows, q, coverage = ledger(out, root, dict(method_sha256=method, evaluator_sha256=assessor))
    num_pairs = validate_pairing(q)
    registry = [{**r, "lineage": "|".join(r["lineage"]), "blockers": "|".join(r["blockers"])} for r in rows]
    approvals = [
        dict(
            id=r["id"],
            binding=r["binding"],
            reviewer=None,
            independent=None,
            decision=None,
            findings={k: "" for k in QUESTIONS},
        )
        for r in rows
    ]
    info = load(out / "checks/freeze.json")
    files_ref = {
        "dataset/exclusions.csv",
        "dataset/nominations.csv",
        "dataset/quantitative_controls.csv",
        "dataset/screening_policy.json",
        "dataset/review_status.csv",
        "dataset/coverage_gaps.csv",
        "dataset/review_templates.json",
        "queue/run_matrix.csv",
        "queue/guidance.md",
        "queue/compatibility.csv",
        "queue/budget.md",
        "queue/stop_rules.md",
        "method/capability_manifest.json",
        "intake/intake.json",
        "checks/freeze.json",
        "checks/commission/costs.csv",
        "intake/source_evidence.json",
        "intake/revision_screen.json",
    }
    if not check:
        queue.mkdir(exist_ok=True)
        save(root / "review_status.csv", registry)
        save(root / "coverage_gaps.csv", coverage)
        dump(root / "review_templates.json", approvals)
        save(queue / "run_matrix.csv", q)
        (queue / "guidance.md").write_text(GUIDANCE + "\n", encoding="utf-8")
        save(
            queue / "compatibility.csv",
            [
                {"method": a, "use": b, "status": c, "limits": d}
                for a, b, c, d in (
                    ("Generic-Native", "全部离线委托", "主比较", "无天工 CLI 或技能，共用本地读写和原件"),
                    ("TianGong-Native", "全部离线委托", "主比较", "完整方法。固定同一模型、预算和输入"),
                    (
                        "ModularRAG-LCA",
                        "检索、映射、建模",
                        "待对齐",
                        "仅为仓库的兼容配置。须证明能交同一离线候选并维护状态",
                    ),
                    ("RolePipeline-MAS", "角色分工流程", "待对齐", "需统一返修额度、工具权限、预算和提交口"),
                    (
                        "openLCA / USLCI",
                        "历史直接采购与分配",
                        "独立开发例",
                        "存档与格式证据，不参与智能体排名",
                    ),
                    ("TianGong-Tool-Only", "机制分析", "不占主预算", "CLI 与技能配套。当前仅比较完整系统"),
                    ("Neon / DSH", "宿主或低价路由", "不占主预算", "改变模型或宿主，需独立报告预算与授权"),
                )
            ],
        )
        cost = read(out / "checks/commission/costs.csv")
        durations = [
            float(r["wall_time_seconds"])
            for r in cost
            if r["family"] == "Astra"
            and r["paradigm"] in ("天工完整组", "通用原生")
            and r["wall_time_seconds"]
        ]
        now = sum(r["eligible"] for r in rows)
        (queue / "budget.md").write_text(
            "# 正式运行预算草案\n\n当前 " + str(now) + " 个通过独立验题的委托，已授权作答和评审各 0 次。"
            "主比较按合格委托数 N 计 2N 次，指引对照按预先指定且合格的 K 项另计 2K 次。"
            "32 个委托、12 个指引对照是容量上限。64 次主比较加 24 次指引对照，共 88 个作答位置。"
            "同一委托的阶段、参考流和使用方不增加独立样本数。指引对照仅改变调查提示。\n\n"
            f"时间参照来自 EP-02 的 {len(durations)} 个 Astra 原生组和完整组阶段。"
            f"每阶段 {min(durations) / 60:.1f} 至 {max(durations) / 60:.1f} 分钟。若全部位置各做一个阶段且落在该区间，"
            f"主组串行合计约 {min(durations) * 64 / 3600:.1f}–{max(durations) * 64 / 3600:.1f} 小时，"
            f"含对照约 {min(durations) * 88 / 3600:.1f}–{max(durations) * 88 / 3600:.1f} 小时。"
            "这只是按旧任务折算的情景，不能据此估计新任务的置信区间或现金支出。\n\n"
            "每次可审提交安排一次独立科学盲审。普通件预抽核、严重分歧、额外阶段、异常恢复和补审分别记账。"
            "历史美元成本缺失，保留空值。超时、失败和缓存也入账。不得启用按量付费通道。"
            "正式限时、token 上限、可恢复故障和审核席位待在运行前统一签定。\n",
            encoding="utf-8",
        )
        (queue / "stop_rules.md").write_text(
            "# 停止与记账\n\n"
            "1. 本表只预算。资格为零、未获正式运行授权、最终预算未定、配对材料或方法哈希不符时停止。"
            "旧 Set B 的技术检查不替代新题验题和评委校准。\n"
            "2. 两组同一 Codex 宿主、同一模型与推理强度、同一时限和 token 额度。只读原件、同版初始库和相同代理政策。"
            "禁用联网、第三方调用、远程数据库与跨题历史。发现泄漏须封存并暂停受影响的来源簇。\n"
            "3. 不追加科学返修回合。仅在有证据的基础设施故障下按统一预案恢复。超时、部分成果、所有尝试和缺失费用都保留。"
            "首个正常提交锁定。禁止根据成绩重新挑题、换组或删除低分。\n"
            "4. 一份委托一次独立科学判读。盲审材料与程序事实分开。未验证、缺评、失败和明确反例分别统计。"
            "对照间初始库、题面和授权不一致时拒绝计算配对差。主会话在离线运行结束后统一复核一遍。\n",
            encoding="utf-8",
        )
    expected = dict(
        schema="lci-bench.preparation.v1",
        scope="screening_only",
        authorized=False,
        method_sha256=method,
        evaluator_sha256=assessor,
        evaluator_files=code,
        assignment_seed=SEED,
        binding_sha256=digest(rows),
        review_questions=QUESTIONS,
        planned_pairs=num_pairs,
        slots=len(q),
        guidance_slots=sum(x["mode"] == "guidance" for x in q),
        screened=len(rows),
        eligible=sum(r["eligible"] for r in rows),
        blocked=sum(bool(r["blockers"]) for r in rows),
        old_set_b_human_gate=info["p10_status"],
        python=platform.python_version(),
        git_base=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        artifacts={k: document_sha256(out / k) for k in sorted(files_ref)},
    )
    dest = root / "release_manifest.json"
    if check:
        if digest(load(dest)) != digest(expected) or digest(read(queue / "run_matrix.csv")) != digest(
            [{k: str(v) for k, v in item.items()} for item in q]
        ):
            raise ValueError("Release inventory drift")
        validate_pairing(read(queue / "run_matrix.csv"))
    else:
        dump(dest, expected)
    print({k: expected[k] for k in ("scope", "authorized", "screened", "eligible", "slots", "planned_pairs")})


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if not args.out.resolve().is_relative_to(ROOT / "runs"):
        ap.error("Keep release inventories under local runs/")
    make(args.out, check=args.check)
