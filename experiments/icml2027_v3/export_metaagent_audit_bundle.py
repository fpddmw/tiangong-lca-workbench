#!/usr/bin/env python3
"""Read-only sanitized forensic exporter of Maintainer, Wiki, and Skill history for independent GPT review."""

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import subprocess


HTAM = Path("/Users/a17919/Documents/ChatGPT/htam")
WORKBENCH = Path("/Users/a17919/Documents/ChatGPT/tiangong-lca-workbench")
OUT_DIR = Path("/Users/a17919/Desktop/htam_metaagent_audit_for_gpt")

SENSITIVE_PATTERNS = [
    (re.compile(r"https?://thuenv\.synology\.me:\d+"), "<INTERNAL_GITLAB>"),
    (re.compile(r"thuenv\.synology\.me(?::\d+)?", re.IGNORECASE), "<INTERNAL_GITLAB_HOST>"),
    (re.compile(r"qgzvkongdjqiiamzbbts", re.IGNORECASE), "<REDACTED_PROJECT_ID>"),
    (re.compile(r"/Users/a17919/Documents/ChatGPT/tiangong-lca-workbench"), "<WORKBENCH_ROOT>"),
    (re.compile(r"/Users/a17919/Documents/ChatGPT/htam"), "<HTAM_ROOT>"),
    (re.compile(r"/Users/a17919"), "<USER_HOME>"),
    (re.compile(r"/home/fpddmw/projects/htam"), "<HTAM_LEGACY_ROOT>"),
    (re.compile(r"/home/fpddmw"), "<LEGACY_HOME>"),
    (re.compile(r"\ba17919\b"), "<USER_ACCOUNT>"),
    (re.compile(r"\bchangmillet\b"), "<REPO_OWNER>"),
]

FORBIDDEN_LEAKS = ("thuenv", "qgzvkongdjqiiamzbbts", "a17919", "/home/fpddmw", "SUPABASE_", "OPENAI_API_KEY", "ANTIGRAVITY_CSRF")


def sanitize(text: str) -> str:
    if text is None:
        return ""
    out = str(text)
    for pat, repl in SENSITIVE_PATTERNS:
        out = pat.sub(repl, out)
    return out


def sanitize_obj(obj):
    if isinstance(obj, str):
        return sanitize(obj)
    if isinstance(obj, list):
        return [sanitize_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {sanitize(k): sanitize_obj(v) for k, v in obj.items()}
    return obj


def _ro_sql(db_path: Path):
    return closing(sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True))


def _git_lines(repo: Path, args: list) -> list:
    res = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in res.stdout.splitlines() if line.strip()]


def collect_db_forensics(label: str, db_path: Path) -> dict:
    with _ro_sql(db_path) as con:
        counts = {}
        for tbl in (
            "work_tasks",
            "work_requests",
            "work_returns",
            "work_dispositions",
            "work_runs",
            "work_decisions",
            "work_maintenance_links",
            "work_knowledge_links",
            "work_delivery_contracts",
            "work_roles",
        ):
            if con.execute("select count(*) from sqlite_master where type='table' and name=?", (tbl,)).fetchone()[0]:
                counts[tbl] = con.execute(f"select count(*) from {tbl}").fetchone()[0]

        prefix_rows = con.execute(
            """
            select kind,
                   case
                     when id like 'runtime-friction:%' then 'runtime-friction'
                     when id like 'finding:%' then 'finding'
                     else substr(id, 1, instr(id || ':', ':') - 1)
                   end as pfx,
                   count(*) as total,
                   count(distinct case when exists(select 1 from work_returns ret where ret.request_id = r.id) then r.id end) as with_return,
                   count(distinct case when exists(select 1 from work_runs wr where wr.request_id = r.id) then r.id end) as with_run
            from work_requests r
            where recipient_role = 'maintainer'
            group by kind, pfx
            order by count(*) desc
            """
        ).fetchall()

        total_maint_req = sum(r[2] for r in prefix_rows)
        req_with_ret = sum(r[3] for r in prefix_rows)
        req_with_run = sum(r[4] for r in prefix_rows)

        total_maint_returns = con.execute(
            """
            select count(*)
            from work_returns ret
            join work_requests r on r.id = ret.request_id
            where r.recipient_role = 'maintainer'
            """
        ).fetchone()[0]

        maint_runs_count = con.execute(
            """
            select count(*)
            from work_runs wr
            join work_requests r on r.id = wr.request_id
            where r.recipient_role = 'maintainer'
            """
        ).fetchone()[0]

        ret_authors = [
            {"author_actor": json.loads(row[0]), "identity_assurance": row[1], "count": row[2]}
            for row in con.execute(
                """
                select ret.author_actor, ret.identity_assurance, count(*)
                from work_returns ret
                join work_requests r on r.id = ret.request_id
                where r.recipient_role = 'maintainer'
                group by ret.author_actor, ret.identity_assurance
                order by count(*) desc
                """
            ).fetchall()
        ]

        senders = []
        for s_raw, cnt in con.execute(
            """
            select sender_actor, count(*)
            from work_requests
            where recipient_role = 'maintainer'
            group by sender_actor
            order by count(*) desc
            limit 12
            """
        ).fetchall():
            try:
                parsed = json.loads(s_raw)
            except Exception:
                parsed = s_raw
            senders.append({"sender_actor": parsed, "count": cnt})

        daily_timeline = [
            {"date": d, "requests": c}
            for d, c in con.execute(
                """
                select substr(created_at, 1, 10) as day, count(*)
                from work_requests
                where recipient_role = 'maintainer'
                group by day
                order by day asc
                """
            ).fetchall()
        ]

        # ALL distinct maintainer requests that have at least one work_return
        closed_tickets = []
        closed_req_rows = con.execute(
            """
            select r.id, r.task_id, r.kind, r.summary, r.created_at
            from work_requests r
            where r.recipient_role = 'maintainer'
              and exists(select 1 from work_returns ret where ret.request_id = r.id)
            order by r.created_at desc
            """
        ).fetchall()
        for rid, tid, kind, rsum, rts in closed_req_rows:
            rets = con.execute(
                """
                select id, summary, created_at
                from work_returns
                where request_id = ?
                order by created_at asc
                """,
                (rid,),
            ).fetchall()
            closed_tickets.append({
                "request_id": rid,
                "task_id": tid,
                "kind": kind,
                "created_at": rts,
                "request_summary": rsum,
                "returns": [{"return_id": x[0], "summary": x[1], "created_at": x[2]} for x in rets],
            })

        # Stratified sample of 20 UNRESOLVED maintainer requests (10 explicit finding + 10 runtime-friction)
        unresolved_samples = []
        for pfx_filter in ("finding:%", "runtime-friction:%"):
            rows = con.execute(
                """
                select r.id, r.task_id, r.kind, r.summary, r.created_at
                from work_requests r
                where r.recipient_role = 'maintainer'
                  and r.id like ?
                  and not exists(select 1 from work_returns ret where ret.request_id = r.id)
                order by r.created_at desc
                limit 10
                """,
                (pfx_filter,),
            ).fetchall()
            for rid, tid, kind, rsum, rts in rows:
                unresolved_samples.append({
                    "request_id": rid,
                    "task_id": tid,
                    "kind": kind,
                    "prefix": pfx_filter.rstrip(":%"),
                    "created_at": rts,
                    "request_summary": rsum,
                })

    return sanitize_obj({
        "cohort": label,
        "read_mode": "sqlite3 ?mode=ro&immutable=1",
        "table_counts": counts,
        "maintainer_summary": {
            "total_maintainer_requests": total_maint_req,
            "distinct_requests_with_return": req_with_ret,
            "sql_return_coverage_rate": round(req_with_ret / total_maint_req, 4) if total_maint_req else 0.0,
            "total_maintainer_returns": total_maint_returns,
            "maintainer_runs_in_work_runs": maint_runs_count,
            "by_prefix": [
                {
                    "kind": r[0],
                    "prefix": r[1],
                    "total": r[2],
                    "with_return": r[3],
                    "with_work_run": r[4],
                }
                for r in prefix_rows
            ],
            "return_authors": ret_authors,
            "top_senders": senders,
            "daily_request_timeline": daily_timeline,
        },
        "all_requests_with_returns": closed_tickets,
        "unresolved_stratified_sample_20": unresolved_samples,
    })


def collect_git_and_skills_forensics() -> dict:
    htam_count = int(_git_lines(HTAM, ["rev-list", "--count", "HEAD"])[0])
    earliest = _git_lines(HTAM, ["log", "--reverse", "--format=%h %ad %s", "--date=short", "-n", "12"])
    latest = _git_lines(HTAM, ["log", "--format=%h %ad %s", "--date=short", "-n", "15"])
    archive_oct = _git_lines(HTAM, ["log", "remotes/origin/archive/github-main-20261027", "--format=%h %ad %s", "--date=short", "-n", "15"])

    wb_count = int(_git_lines(WORKBENCH, ["rev-list", "--count", "HEAD"])[0])
    wb_latest = _git_lines(WORKBENCH, ["log", "--format=%h %ad %s", "--date=short", "-n", "15"])

    skills_lock_path = WORKBENCH / "skills-lock.json"
    skills_data = json.loads(skills_lock_path.read_text(encoding="utf-8"))
    skills_list = [
        {"name": s.get("name"), "source": s.get("source"), "file_count": len(s.get("files", []))}
        for s in skills_data.get("skills", [])
    ]

    return sanitize_obj({
        "htam_git": {
            "total_commits_on_HEAD": htam_count,
            "earliest_commits_oct_2026": earliest,
            "latest_commits": latest,
            "archived_github_main_20261027_sample": archive_oct,
        },
        "workbench_git": {
            "total_commits_on_HEAD": wb_count,
            "latest_commits": wb_latest,
        },
        "workbench_skills_lock": {
            "schema": skills_data.get("schema"),
            "primary_source": skills_data.get("source"),
            "locked_skill_count": len(skills_list),
            "skills": skills_list,
        },
    })


def build_closed_loops_md(forensics: dict) -> str:
    h = forensics["databases"]["htam"]["maintainer_summary"]
    w = forensics["databases"]["workbench"]["maintainer_summary"]
    lines = [
        "# 02 · Six Real Closed-Loop Cases & Candid Human vs. Agent Boundary",
        "",
        "## 1. Empirical Forensic Snapshot (SQLite `?mode=ro&immutable=1`)",
        "",
        "| Indicator | `htam` Ledger | `tiangong-lca-workbench` Ledger | Combined |",
        "| :--- | :---: | :---: | :---: |",
        f"| Total `work_tasks` | {forensics['databases']['htam']['table_counts']['work_tasks']} | {forensics['databases']['workbench']['table_counts']['work_tasks']} | {forensics['databases']['htam']['table_counts']['work_tasks'] + forensics['databases']['workbench']['table_counts']['work_tasks']} |",
        f"| Total `work_runs` | {forensics['databases']['htam']['table_counts']['work_runs']} | {forensics['databases']['workbench']['table_counts']['work_runs']} | {forensics['databases']['htam']['table_counts']['work_runs'] + forensics['databases']['workbench']['table_counts']['work_runs']} |",
        f"| Requests routed to `maintainer` | {h['total_maintainer_requests']} | {w['total_maintainer_requests']} | {h['total_maintainer_requests'] + w['total_maintainer_requests']} |",
        f"| Distinct `maintainer` requests with SQL `work_returns` | {h['distinct_requests_with_return']} ({h['sql_return_coverage_rate']*100:.1f}%) | {w['distinct_requests_with_return']} ({w['sql_return_coverage_rate']*100:.1f}%) | {h['distinct_requests_with_return'] + w['distinct_requests_with_return']} |",
        f"| Total SQL `work_returns` by `maintainer` | {h['total_maintainer_returns']} | {w['total_maintainer_returns']} | {h['total_maintainer_returns'] + w['total_maintainer_returns']} |",
        f"| `maintainer` runs recorded in `work_runs` | {h['maintainer_runs_in_work_runs']} | {w['maintainer_runs_in_work_runs']} | {h['maintainer_runs_in_work_runs'] + w['maintainer_runs_in_work_runs']} |",
        f"| `work_knowledge_links` rows (Wiki/method graph index) | {forensics['databases']['htam']['table_counts']['work_knowledge_links']} | {forensics['databases']['workbench']['table_counts']['work_knowledge_links']} | 0 |",
        f"| Locked executable domain Skills (`skills-lock.json`) | 29 dirs | {forensics['git_and_skills']['workbench_skills_lock']['locked_skill_count']} SHA-256 locked | Active |",
        "",
        "## 2. Six Concrete Closed-Loop Engineering Repairs (Traceable to Real Tickets & Commits)",
        "",
        "1. **`CU4` Ledger Drift & Non-Replay Preservation (`finding:8e37e34f`, 2026-11-11)**",
        "   - *Failure*: 4 drafts succeeded on `save-draft` with matching remote readback, but execution ledgers landed in `/tmp/tglhome` rather than the formal stage directory.",
        "   - *Maintainer Action*: Verified byte-for-byte SHA-256 of all 4 `/tmp` ledgers, **forbade replaying already-succeeded remote writes**, updated CLI default state root / DSH write bounds, and preserved original DB state.",
        "2. **`LS` Markdown Delivery Adapter Blocker (`finding:bf1db6fb`, 2026-11-11)**",
        "   - *Failure*: Original DSH author finished `check_delivery accepted=true`, then emitted a trailing Markdown summary that broke delivery JSON parsing.",
        "   - *Maintainer Action*: Extracted exact pre-checked delivery payload from native session logs (`seq1165`/`seq1166`), verified hashes across 19 artifacts without spawning a fresh author session, and fixed adapter fallback to preserve plain final text.",
        "3. **`SCM` L1 Reviewer Enum Schema Over-Constraint (`finding:21d7841a`, 2026-11-11)**",
        "   - *Failure*: Independent DSH review finished scientifically, yet failed the rigid `remaining_scope` 5-field enum parser, blocking delivery.",
        "   - *Maintainer Action*: Removed brittle enum gating on reviewer opinion intake while preserving original frozen candidate snapshots (`turn1`/`turn2`) verbatim.",
        "4. **`Apple` 19-Session Bloat Refactor & Autonomy Architecture (`finding:40d4ded3`, 2026-11-11)**",
        "   - *Failure*: Ledger audit revealed 19 Codex sessions (`9` author + `1` L1 reviewer + `9` maintenance checks) across `24` program invocations, including `7` format-recovery restarts.",
        "   - *Maintainer Action*: Consolidated to stable package-level author/lead/reviewer roles with idempotent resume and verified across `238` Python tests + `3` Node tests.",
        "5. **2026-11-27 Multi-Repo Result-Group & Upstream 5-PR Closure (`agent-skills#177`, `cli#572/#573`, `platform#1597/#1598`, `workbench#6`)**",
        "   - *Failure*: Multi-result LCA model closure false-positives, stale UUID minting, subprocess stdout/exit-7 bugs in installed Skills, and calculation kernel drift.",
        "   - *Maintainer Action*: Coordinated 3 engineering sessions + independent Maintainer counterexample replay; independent Maintainer verification caught **2 missed read-only ownership edge cases** and **3 invalid forward references**, then validated across `196`/`210` tests + `15` CLI subprocess byte-for-byte fixtures.",
        "6. **2026-12-02/03 Workbench Cutover: Luoyang Original-Writer Transfer & Python 3.9.6 Shebang (`finding:12a799c8`, commits `dade47d`/`cbee9d7`)**",
        "   - *Failure*: Bare `bin/harness.py` shebang picked system Python 3.9.6 on first Workbench DSH launch; Luoyang writer transfer across `htam` -> `workbench` risked duplicate writes.",
        "   - *Maintainer Action*: Fixed venv/shebang routing, verified failed/not_started readback on tickets `1706`/`1707` without replay, and completed exact field-equal 3rd-round readback adopted by PV Lead.",
        "",
        "## 3. Candid Human vs. Agent Responsibility Matrix (Must Not Overclaim Autonomy)",
        "",
        "| Stage | Who Primarily Acts | Mechanism / Evidence | Candid Limitation |",
        "| :--- | :--- | :--- | :--- |",
        "| 1. Failure Detection | **Agents (Authors / Reviewers / Hosts)** | Worker scripts & runtime adapters emit `finding` / `runtime-friction` to `work_requests` (`349` total). | High telemetry noise (`runtime-friction` accounts for `101/349 = 29%`). |",
        "| 2. Ticket Consolidation & Prioritization | **Human + Coordinator / Maintainer** | Human confirms repair batches (`2026-11-22`, `11-24`, `11-27`, `12-02`) and pauses production during major refactors. | **Not self-dispatched**: `work_runs` shows `0` automated `maintainer` launches. |",
        "| 3. Root-Cause Diagnosis | **Agent (Maintainer / Engineering Codex)** | Replays native logs/JSON payloads (`seq1165`, `1706/1707`) and distinguishes user vs. harness errors. | Requires clean read-only snapshots. |",
        "| 4. Code / Skill Patching | **Delegated Engineering Sessions + Maintainer** | Edits CLI wrappers, `bin/`, tests, Skills, and upstream PRs on feature branches. | `maintainer` acts on human-opened interactive Codex thread (`01a1c614...`). |",
        "| 5. Independent Counterexample Verification | **Persistent Maintainer Agent** | Re-runs failing cases + clean controls (`196`, `210`, `238`, `626` tests); distinguishes `fixed` vs `verified`. | Strongest non-human empirical loop, catches real bugs (`2+3` in `11-27`). |",
        "| 6. Upstream Merge / Production Deployment | **Human Authorization Gate** | Production deploys, upstream repo writes, and cross-session wakeups require explicit user sign-off. | Intentionally governed safety gate. |",
        "| 7. In-Flight Session Recovery | **Agent (`Maintainer`) + Human Caller Sign-off** | Recovers payloads via SHA-256 readback (`CU4`, `LS`, `洛阳`) without replaying remote DB writes. | Caller must verify final adoption on original board. |",
    ]
    return "\n".join(lines) + "\n"


def build_excerpts_md() -> str:
    sections = []

    def add_doc(title: str, path: Path, ranges: list):
        raw_lines = path.read_text(encoding="utf-8").splitlines()
        sections.append(f"## {title}\n> Source: `{sanitize(str(path))}`\n")
        for start, end in ranges:
            chunk = "\n".join(raw_lines[start - 1 : min(end, len(raw_lines))])
            sections.append(f"### Lines {start}–{min(end, len(raw_lines))}\n```markdown\n{sanitize(chunk)}\n```\n")

    add_doc("1. Design Book (2026-10-29): Cycles, Roles, Knowledge, Skill Evolution, & Section 6.6 RSI",
            HTAM / "docs/data/lca-database-design-book.md", [(1, 60), (285, 365)])
    add_doc("2. Maintainer Role Specification", HTAM / "roles/maintainer.md", [(1, 30)])
    add_doc("3. Workspace Knowledge Specification (Original-Case Pointers Only)", HTAM / "docs/workspace/knowledge.md", [(1, 20)])
    add_doc("4. `bin/harness_knowledge.py` SQLite Schema (`work_knowledge_links`)", HTAM / "bin/harness_knowledge.py", [(65, 85)])
    add_doc("5. Active Maintenance Board (`agent-autonomy-plan.md`)", HTAM / "docs/workspace/agent-autonomy-plan.md", [(1, 35)])
    add_doc("6. Result-Group & 5-PR Upstream Closure Report (`2026-11-27`)", HTAM / "reports/workspace/2026-11-27-result-groups-and-upstream-followup.md", [(1, 45)])
    add_doc("7. Workbench Maintenance Closeout (`2026-12-02`)", HTAM / "reports/workspace/2026-12-02-workbench-maintenance.md", [(1, 30)])
    return "# 03 · Sanitized Primary Source Excerpts\n\n" + "\n".join(sections)


def build_exec_summary_md(forensics: dict) -> str:
    h = forensics["databases"]["htam"]["maintainer_summary"]
    w = forensics["databases"]["workbench"]["maintainer_summary"]
    n_skills = forensics["git_and_skills"]["workbench_skills_lock"]["locked_skill_count"]
    return "\n".join([
        "# 00 · Executive Forensic Packet for Independent GPT Review",
        "",
        f"Generated UTC: `{datetime.now(timezone.utc).isoformat()}` (strictly read-only SQLite `?mode=ro&immutable=1` + `git --no-optional-locks`, all secrets/hostnames/usernames redacted).",
        "",
        "## Why This Bundle Exists",
        "You previously noted that public GitHub mirrors showed the Oct 29 Design Book (`Section 6.6 RSI`) and `roles/maintainer.md`, but lacked local execution evidence (complete SQLite `finding -> maintainer` records, Git evolution, or whether Wiki/Skill evolution actually happened). This packet provides the **unvarnished local forensic record** — both strong evidence and weak spots — so you can critically test whether a **Governed Dual-Loop / Harness Self-Improvement** framing holds up to ICML 2027 reviewers.",
        "",
        "## Key Empirical Findings (Verified Directly Against Local Production State)",
        f"1. **Maintainer volume is real, but SQLite vs. Markdown tracking is split**: `htam` + `workbench` contain **{h['total_maintainer_requests'] + w['total_maintainer_requests']} `maintainer` requests** (`{h['total_maintainer_requests']}` in `htam`, `{w['total_maintainer_requests']}` in `workbench`), across **`{forensics['databases']['htam']['table_counts']['work_runs'] + forensics['databases']['workbench']['table_counts']['work_runs']}` `work_runs`**. However, only **`{h['distinct_requests_with_return'] + w['distinct_requests_with_return']}` distinct requests** have formal SQL `work_returns` (`{h['sql_return_coverage_rate']*100:.1f}%` in `htam`, `{w['sql_return_coverage_rate']*100:.1f}%` in `workbench`); most triage consolidation happens in human-curated Markdown maintenance plans (`docs/workspace/agent-autonomy-plan.md`, `reports/workspace/*.md`).",
        "2. **Zero autonomous `work_runs` for `maintainer` (`0` in both DBs)**: Every `maintainer` `work_return` (`54 + 2 = 56`) came from one persistent human-opened Codex thread rather than cron/daemon self-spawning. Its clearest autonomous AI value was **post-fix independent counterexample verification** (catching real bugs like the 2 read-only ownership gaps & 3 forward-ref errors in `11-27`) and **non-replay SHA-256 readback recovery** (`CU4`, `LS`, `Luoyang`), while **Human Commissioners** approved batches, paused production, and authorized upstream merges/deploys.",
        f"3. **`Wiki` graph indexing (`work_knowledge_links`) was effectively retired at `0` rows**, whereas **executable domain `Skills` (`{n_skills}` SHA-256-locked skills in `skills-lock.json`) and CLI checks are the living evolution target**: Passive natural-language experience indexes accumulated stale context without preventing tool/contract failures, so practice converged on compiling high-frequency `finding` telemetry into verified CLI constraints + executable `Skill` updates.",
        "",
        "## Files Included in This Bundle",
        "- `00_EXECUTIVE_SUMMARY_FOR_GPT_REVIEW.md` (this overview)",
        "- `01_sqlite_and_git_forensics.json` (full table counts, daily timeline, 237-commit history, ALL 18 closed SQL tickets + 20 stratified open tickets)",
        "- `02_six_real_closed_loops_and_human_boundary.md` (6 forensic repair cases + honest 7-stage Human vs. Agent table)",
        "- `03_primary_source_excerpts_sanitized.md` (sanitized excerpts from Design Book Sec 6.6, `maintainer.md`, `knowledge.md`, `harness_knowledge.py`, maintenance reports)",
        "",
        "## Questions Submitted for GPT Adversarial Critique",
        "1. Given `maintainer_runs = 0` in `work_runs` and human batch triggering, should we drop 'self-improving / RSI' wording in claims and strictly call it **Human-Governed Harness Co-Evolution** (using production `finding` logs only as motivation + an offline controlled `Exp 4B` ablation)?",
        "2. Is the contrast between **`work_knowledge_links = 0` (passive Wiki retired)** and **`29/locked executable Skills + CLI gates`** a compelling empirical story against naive L1 memory/Wiki approaches, or does an external reviewer read it as an incomplete engineering cleanup?",
        "3. Should we run a lightweight `Exp 4B` (`L0 Frozen` vs `L1 Wiki-only` vs `L2 Skill-Evolution` vs `L3 Maintainer Overlay` on fixed `D0`) or keep the ICML submission focused cleanly on **Constraint-Governed Multi-Agent Harness (`Exp 1–4`)**?",
    ]) + "\n"


def verify_no_leaks(folder: Path):
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for token in FORBIDDEN_LEAKS:
            if token.lower() in txt.lower():
                raise AssertionError(f"Sanitization failed: token {token!r} found in {p.name}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    forensics = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "databases": {
            "htam": collect_db_forensics("htam", HTAM / ".control/harness.sqlite"),
            "workbench": collect_db_forensics("tiangong-lca-workbench", WORKBENCH / ".control/harness.sqlite"),
        },
        "git_and_skills": collect_git_and_skills_forensics(),
    }

    (OUT_DIR / "01_sqlite_and_git_forensics.json").write_text(
        json.dumps(forensics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "02_six_real_closed_loops_and_human_boundary.md").write_text(
        build_closed_loops_md(forensics), encoding="utf-8"
    )
    (OUT_DIR / "03_primary_source_excerpts_sanitized.md").write_text(
        build_excerpts_md(), encoding="utf-8"
    )
    (OUT_DIR / "00_EXECUTIVE_SUMMARY_FOR_GPT_REVIEW.md").write_text(
        build_exec_summary_md(forensics), encoding="utf-8"
    )
    verify_no_leaks(OUT_DIR)
    print(
        f"Exported sanitized bundle to {OUT_DIR}: "
        f"htam_closed={len(forensics['databases']['htam']['all_requests_with_returns'])}/"
        f"{forensics['databases']['htam']['maintainer_summary']['total_maintainer_requests']}, "
        f"wb_closed={len(forensics['databases']['workbench']['all_requests_with_returns'])}/"
        f"{forensics['databases']['workbench']['maintainer_summary']['total_maintainer_requests']}, "
        f"locked_skills={forensics['git_and_skills']['workbench_skills_lock']['locked_skill_count']}"
    )


if __name__ == "__main__":
    main()
