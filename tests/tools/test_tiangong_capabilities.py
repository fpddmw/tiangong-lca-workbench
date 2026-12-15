import json
from pathlib import Path
import shlex
import sys

import pytest

from lci_bench import REPO_ROOT
from lci_bench.cli_db import dispatch_db_command
from lci_bench.experiment_runner import execute_stage_run, prepare_stage_run
from lci_bench.paradigm_configs import get_paradigm_spec
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox
from lci_bench.store import TidasStore
from lci_bench.tool_boundary import scientific_queue
from lci_bench.workspace_assets import INDEX_NAME, TIANGONG_WORKFLOW_SKILLS, mount_assets
from scripts.preflight_workspace import preflight
from tests.lci_bench.fixtures import (
    FLOW_COMP_UUID,
    FLOW_EMIT_UUID,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_flow,
    make_process,
    seed_base_db_and_corpus,
)

CONFIGS = (
    ("Generic-Native", False, False, False, False),
    ("TianGong-Tool-Only", True, False, False, True),
    ("TianGong-Native-Stock", True, True, False, True),
    ("TianGong-Native-NoScientificFeedback", True, True, True, False),
    ("TianGong-Native", True, True, True, True),
    ("TianGong-Native-Audit", True, True, True, True),
)


@pytest.fixture(scope="module", params=CONFIGS, ids=[config[0] for config in CONFIGS])
def prepared(request, tmp_path_factory):
    name, tools, skills, references, feedback = request.param
    stage = tmp_path_factory.mktemp("tiangong-config") / "stage"
    prepare_stage_run(split="set_a", episode_id="EP-27", stage_id="stage_01", paradigm=name, out_dir=stage)
    return stage, name, tools, skills, references, feedback


def test_exact_mounts_and_preflight(prepared):
    stage, name, tools, skills, references, feedback = prepared
    ws = stage / "workspace"
    caps = {
        "mount_workspace_cli": True,
        "mount_tiangong_tools": tools,
        "mount_tiangong_skills": skills,
        "mount_skill_references": references,
        "mount_scientific_feedback": feedback,
    }
    spec = get_paradigm_spec(name)
    for metadata in ("STAGE_TASK.json", ".bench_mode.json"):
        doc = json.loads((ws / metadata).read_bytes())
        assert {key: doc[key] for key in caps} == caps
    assert spec.workspace_capabilities == caps
    assert (ws / "schemas/review-verdict.schema.json").is_file()
    assert (ws / "schemas/tidas/tidas_processes.json").is_file()
    assert (ws / "AGENTS.md").is_file() and (ws / ".venv/bin/python").is_file()
    for l2_path in (
        "tools/workspace",
        "docs/neutral/DATABASE_OBJECTS_AND_FIELDS.md",
        "docs/neutral/WORKSPACE_CLI_AND_FORMAT.md",
        "docs/neutral/SUBMISSION_CONTRACT_AND_EXAMPLE.md",
        ".toolchain/node/bin/node",
        ".venv/bin/node",
        ".venv/bin/lci-ws",
    ):
        assert (ws / l2_path).exists(), f"Missing Layer 2 path {l2_path} on {name}"
    for l3_path in (
        "tools/ts",
        "tools/skill_cli",
        ".toolchain/tiangong-lca",
        ".control",
        ".venv/bin/tiangong-lca",
        ".venv/bin/tiangong-lci-tools",
        "docs/SHARED_TOOLING_GUIDE.md",
        "docs/PRINCIPLES_AND_DATA_RULES.md",
    ):
        assert (ws / l3_path).exists() is tools, f"Layer 3 path {l3_path} mismatch on {name}"
    assert not list((ws / "tools").rglob("*.py"))
    for path in (".agents/skills", "skills"):
        assert (ws / path).exists() is skills
    assert not (ws / ".agents/skills/references").exists()
    assert not (ws / "skills/references").exists()
    for workflow_skill in TIANGONG_WORKFLOW_SKILLS:
        assert (ws / ".agents/skills" / workflow_skill).exists() is references
        assert (ws / "skills" / workflow_skill).exists() is references
    assert not (ws / "skills/scripts").exists()
    assert not (ws / ".agents/skills/scripts").exists()
    prompt = (ws / "STAGE_PROMPT.md").read_text()
    assert ("Domain skills: `skills/`" in prompt) is skills
    assert ("`.venv/bin/tiangong-lca`" in prompt) is tools
    assert spec.enable_independent_review is (name == "TianGong-Native-Audit")
    assert spec.enable_closure_gate is (name == "TianGong-Native-Audit")
    if skills:
        mounted_skills = [p for p in (ws / ".agents/skills").iterdir() if p.is_dir()]
        assert len(mounted_skills) == (25 if references else 22)
        skill = ".agents/skills/process-automated-builder/SKILL.md"
        assert ("## TianGong Workflow & Scientific Skills" in (ws / skill).read_text()) is references
        assert (ws / "skills/process-automated-builder").is_symlink()
    if references:
        assert {f.name for f in (ws / ".agents/skills/lci-scientific-modeling/references").glob("*.md")} == {
            "industrial-calculations.md", "joint-account.md", "topic-electricity.md", "waste-treatment.md"
        }
    assert (ws / "tools/ts/src/joint-account.ts").is_file() is (tools and feedback)
    if references:
        assert (ws / "skills/lci-scientific-modeling").is_symlink()
    report = preflight(ws)
    assert report["ok"], report
    assert report["broken_links"] == report["digest_mismatches"] == []
    assert (report["official_runtime"] or {}).get("version") == ("0.4.6" if tools else None)
    forbidden = ws / ("skills/scripts" if skills else "skills")
    forbidden.mkdir()
    try:
        report = preflight(ws)
        assert not report["ok"]
        assert forbidden.relative_to(ws).as_posix() in report["residual_or_private_paths"]
    finally:
        forbidden.rmdir()


def exchange(index, flow, direction, amount):
    return {"@dataSetInternalID": str(index), "referenceToFlowDataSet": {
        "@type": "flow data set", "@refObjectId": flow, "@version": VER,
    }, "exchangeDirection": direction, "meanAmount": str(amount), "unit": "kg"}


def test_generic_native_neutral_cli_and_commit(tmp_path):
    stage = tmp_path / "stage"
    prepare_stage_run(split="set_a", episode_id="EP-27", stage_id="stage_01", paradigm="generic_native", out_dir=stage)
    ws = stage / "workspace"
    store = TidasStore(ws / "db")
    base, = store.list_entities(kind="process", limit=1)
    staged = make_process(PROC_COMP_UUID, "Candidate", "候选", [exchange(0, FLOW_PROD_UUID, "Output", 1)])
    (ws / "candidate.json").write_text(json.dumps(staged))
    (ws / "manifest.json").write_text('{"abstentions": []}')
    host = tmp_path / "host.py"
    host.write_text('''import json, os, subprocess, sys
from pathlib import Path

assert 'LCI_BENCH_COMMAND_QUEUE' not in os.environ
assert 'TianGong tools:' not in Path(os.environ['LCI_BENCH_PROMPT_FILE']).read_text()
assert '.venv/bin/tiangong-lca' not in Path(os.environ['LCI_BENCH_PROMPT_FILE']).read_text()

def cli(module, *args, code=0):
    result = subprocess.run(['.venv/bin/python', '-m', 'lci_bench.' + module, '--stage-root', '.', *args],
                            capture_output=True, text=True)
    assert result.returncode == code, (args, result.stdout, result.stderr)
    return json.loads(result.stdout) if code == 0 else result.stderr

assert cli('cli_corpus', 'list')['documents']
assert cli('cli_db', 'search', '--query', 'water', '--kind', 'flow')['ok']
assert cli('cli_db', 'list', '--kind', 'process', '--limit', '1')['results']
identity = '--kind', 'process', '--uuid', sys.argv[1], '--version', sys.argv[2]
assert 'processDataSet' in cli('cli_db', 'get', *identity)['dataset']
assert cli('cli_db', 'trace-refs', *identity)['ok']
assert 'requires the TianGong tools capability' in cli('cli_db', 'check-closure', code=2)
ws_help = subprocess.run(['.venv/bin/lci-ws', '--help'], capture_output=True, text=True)
assert ws_help.returncode == 0 and 'Usage: lci-ws' in ws_help.stdout
ws_trace = subprocess.run(['.venv/bin/lci-ws', 'db', 'trace-refs', *identity, '--json'], capture_output=True, text=True)
assert ws_trace.returncode == 0 and json.loads(ws_trace.stdout)['ok']
assert cli('cli_db', 'validate-schema', '--input', 'candidate.json')['ok']
assert cli('cli_db', 'stage', '--input', 'candidate.json')['staged']
assert cli('cli_db', 'save-manifest', '--input', 'manifest.json')['ok']
assert cli('cli_commit', '--disable-state-gate', '--disable-review-gate')['committed']
print(json.dumps({'usage': {'input_tokens': 10, 'output_tokens': 2, 'total_tokens': 12}}))
''')
    result = execute_stage_run(stage_dir=stage, host_cmd=shlex.join((sys.executable, str(host), base["uuid"], base["version"])))
    assert result["exit_code"] == 0, {p.name: p.read_text() for p in (stage / ".bench_control/logs").glob("*.stderr.log")}
    assert result["telemetry"]["roles_executed"] == ["autonomous"]
    assert store.get("process", PROC_COMP_UUID, VER) == staged
    with pytest.raises(PermissionError, match="TianGong tools capability"):
        with scientific_queue(ws, control_dir=stage / ".bench_control"):
            pytest.fail("Generic workspace admitted the science queue")


def test_public_science_tools_projection_and_impact_in_seatbelt(tmp_path):
    source_db, _ = seed_base_db_and_corpus(tmp_path / "seed", cow=True)
    ws = tmp_path / "workspace"
    ws.mkdir()
    source_db.rename(ws / "db")
    (ws / "staging").mkdir()
    mount_assets(ws, paradigm_key="tiangong_native")
    control = tmp_path / ".bench_control"
    control.mkdir()
    private = ws / "private_eval"
    private.mkdir()
    secret = private / "control.json"
    secret.write_text('{"uuid":"secret-evaluator-control"}')
    (control / "hidden.json").write_text(secret.read_text())

    store = TidasStore(ws / "db")
    store.put_dataset(make_flow(FLOW_COMP_UUID, "Downstream product", "下游产品"))
    store.put_dataset(make_process(PROC_COMP_UUID, "Public consumer", "公共消耗方", [
        exchange(0, FLOW_COMP_UUID, "Output", 1), exchange(1, FLOW_PROD_UUID, "Input", 2),
    ]))
    store.put_dataset({"LCIAMethodDataSet": {
        "LCIAMethodInformation": {"dataSetInformation": {
            "common:UUID": "00000000-0000-4000-8000-000000000801", "name": "EF 3.1 Climate change",
        }},
        "characterisationFactors": {"factor": [{"meanValue": "1", "referenceToFlowDataSet": {
            "@type": "flow data set", "@refObjectId": FLOW_EMIT_UUID, "@version": VER,
        }}]},
        "administrativeInformation": {"publicationAndOwnership": {"common:dataSetVersion": VER}},
    }})
    original = store.get("process", PROC_BASE_UUID, VER)
    staged = make_process(PROC_BASE_UUID, "Supplier variant", "供应商变体", [
        exchange(0, FLOW_PROD_UUID, "Output", 1), exchange(1, FLOW_EMIT_UUID, "Output", 0.45),
    ])
    dispatch_db_command(ws, "stage", payload=staged)
    tool = ws / ".venv/bin/tiangong-lci-tools"
    with scientific_queue(ws, control_dir=control) as (queue, state):
        def run(command, directory="staging"):
            return run_cli_in_os_sandbox(
                [tool, command, directory, "--json"],
                cwd=ws, writable_roots=(ws,), control_dir=control, extra_denied=(state,), deny_network=True,
                extra_env={"LCI_BENCH_WORKSPACE": str(ws), "LCI_BENCH_COMMAND_QUEUE": str(queue)},
            )

        results = []
        for command in ("projection", "impact-probe"):
            response = run(command)
            assert response.returncode == 0, (response.stdout, response.stderr)
            assert "secret-evaluator-control" not in response.stdout
            assert INDEX_NAME not in response.stdout
            results.append(json.loads(response.stdout))
        projection, impact = results
        row = projection["processes"][f"process/{PROC_BASE_UUID}@{VER}"]
        assert row["explicit_mass_units_kg"]["output"] == pytest.approx(1.45)
        assert row["direct_biosphere_climate_estimate"]["kg_co2e"] == pytest.approx(0.45)
        assert impact["consumer_count"] == 1
        consumer = impact["consumers"][f"process/{PROC_COMP_UUID}@{VER}"]
        assert consumer["before"]["climate_change_kg_co2e"] == pytest.approx(0.30)
        assert consumer["after"]["climate_change_kg_co2e"] == pytest.approx(0.90)
        assert consumer["delta_kg_co2e"] == pytest.approx(0.60)
        assert consumer["applicability_warnings"] == []
        outside = run("projection", str(private))
        assert outside.returncode != 0 and "outside the authorized workspace scope" in outside.stderr
        (ws / "staging/redirect.json").symlink_to(secret)
        redirected = run("impact-probe")
        assert redirected.returncode != 0 and "regular file" in redirected.stderr
    assert store.get("process", PROC_BASE_UUID, VER) == original
    assert not list(ws.rglob(INDEX_NAME))


def test_no_scientific_feedback_blocks_feedback_tools_but_keeps_db_corpus_flow(tmp_path):
    import shutil

    source_db, source_corpus = seed_base_db_and_corpus(tmp_path / "seed", cow=True)
    ws = tmp_path / "workspace"
    ws.mkdir()
    source_db.rename(ws / "db")
    source_corpus.rename(ws / "corpus")
    (ws / "staging").mkdir()
    control = tmp_path / "control"
    control.mkdir()
    shutil.copytree(ws / "db", control / "db_before_snapshot")
    mount_assets(ws, spec=get_paradigm_spec("TianGong-Native-NoScientificFeedback"))
    assert not (ws / "tools/ts/src/closure.ts").exists()
    assert not (ws / "tools/ts/src/projection.ts").exists()
    assert (ws / "tools/ts/src/cli.ts").is_file()
    assert (ws / "tools/ts/src/flow-tool.ts").is_file()
    tool = ws / ".venv/bin/tiangong-lci-tools"
    lca_tool = ws / ".venv/bin/tiangong-lca"

    with scientific_queue(ws, control_dir=control) as (queue, state):
        for cmd in ("closure", "projection", "impact-probe"):
            res = run_cli_in_os_sandbox(
                [tool, cmd, "--json"],
                cwd=ws,
                writable_roots=(ws,),
                control_dir=control,
                extra_denied=(state, REPO_ROOT / "domain"),
                deny_network=True,
                extra_env={"LCI_BENCH_WORKSPACE": str(ws), "LCI_BENCH_COMMAND_QUEUE": str(queue)},
            )
            assert res.returncode != 0
            assert (
                "disabled" in res.stderr.lower()
                or "scientific feedback capability" in res.stderr.lower()
            )

        res_direct = run_cli_in_os_sandbox(
            [tool, "closure", "--json"],
            cwd=ws,
            writable_roots=(ws,),
            control_dir=control,
            extra_denied=(state, REPO_ROOT / "domain"),
            deny_network=True,
            extra_env={"LCI_BENCH_WORKSPACE": str(ws)},
        )
        assert res_direct.returncode != 0
        assert "mount_scientific_feedback=false" in res_direct.stderr

        for ok_args in (
            [tool, "db", "list", "--kind", "process", "--json"],
            [tool, "corpus", "list", "--json"],
            [tool, "flow", "contract", "--json"],
            [lca_tool, "runtime", "describe", "--json"],
        ):
            res_ok = run_cli_in_os_sandbox(
                ok_args,
                cwd=ws,
                writable_roots=(ws,),
                control_dir=control,
                extra_denied=(state, REPO_ROOT / "domain"),
                deny_network=True,
                extra_env={"LCI_BENCH_WORKSPACE": str(ws), "LCI_BENCH_COMMAND_QUEUE": str(queue)},
            )
            assert res_ok.returncode == 0, (ok_args, res_ok.stdout, res_ok.stderr)
