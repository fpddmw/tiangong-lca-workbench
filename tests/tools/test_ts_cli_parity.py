import csv
import gzip
import json
from pathlib import Path
import subprocess

import pytest

from lci_bench import REPO_ROOT
from lci_bench.checks.science_probe import projection as py_projection, read_candidates as py_read_candidates
from lci_bench.experiment_runner import prepare_stage_run
from lci_bench.official_cli import NODE_ENV
from lci_bench.runtime.sandbox import run_cli_in_os_sandbox
from lci_bench.state_gate import check_state_closure
from lci_bench.store import TidasStore
from lci_bench.tool_boundary import scientific_queue
from lci_bench.workspace_assets import DOMAIN, INDEX_NAME
from scripts.preflight_workspace import preflight
from tests.lci_bench.fixtures import PROC_COMP_UUID, make_process


def test_tools_directory_contains_zero_python_files_and_valid_skills():
    assert list((REPO_ROOT / "tools").rglob("*.py")) == []
    skill_dirs = sorted(p for p in (DOMAIN / "skills").iterdir() if p.is_dir())
    assert len(skill_dirs) == 19
    assert not (DOMAIN / "skills/references").exists()
    for skill in skill_dirs:
        assert (skill / "SKILL.md").is_file(), skill.name
        assert (skill / "agents/openai.yaml").is_file(), skill.name


@pytest.fixture(scope="module")
def mounted(tmp_path_factory):
    stages = {}
    for name in ("Generic-Native", "TianGong-Tool-Only", "TianGong-Native"):
        stage = tmp_path_factory.mktemp(name) / "stage"
        prepare_stage_run(split="set_a", episode_id="EP-27", stage_id="stage_01", paradigm=name, out_dir=stage)
        stages[name] = stage
    return stages


def test_bundled_node_native_tests(monkeypatch):
    import os

    candidates = sorted((REPO_ROOT.parent / "tiangong-lca-workbench/.toolchain/node").glob("*/bin/node"), reverse=True)
    override = os.environ.get(NODE_ENV)
    node = Path(override) if override else next(iter(candidates))
    assert subprocess.check_output([node, "--version"], text=True).strip() == "v24.19.0"
    monkeypatch.delenv("LCI_BENCH_COMMAND_QUEUE", raising=False)
    tests = sorted((REPO_ROOT / "tests/tools_ts").glob("*.test.ts"))
    assert tests
    result = subprocess.run([node, "--test", "--no-warnings", *tests], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, (result.stdout, result.stderr)


def test_ts_cli_workspace_capabilities(mounted):
    for name, stage in mounted.items():
        ws = stage / "workspace"
        present = name != "Generic-Native"
        assert (ws / ".venv/bin/tiangong-lci-tools").exists() is present
        assert (ws / "tools/ts").exists() is present
        report = preflight(ws)
        assert report["ok"], report
        if present:
            assert report["official_runtime"]["native_tools_help"] is True


@pytest.fixture(scope="module")
def seatbelt(mounted):
    stage = mounted["TianGong-Native"]
    ws = stage / "workspace"
    control = stage / ".bench_control"
    with scientific_queue(ws, control_dir=control) as (queue, state):
        def run(*args, exit_code=0):
            result = run_cli_in_os_sandbox(
                args, cwd=ws, writable_roots=(ws,), control_dir=control, extra_denied=(state,), deny_network=True,
                extra_env={"LCI_BENCH_COMMAND_QUEUE": str(queue), "LCI_BENCH_WORKSPACE": str(ws)},
            )
            assert result.returncode == exit_code, (args, result.stdout, result.stderr)
            return result

        assert run(".venv/bin/tiangong-lci-tools", "--help").stdout.startswith("Usage:")
        yield ws, run


def test_ts_read_access_and_evidence_parity(seatbelt):
    ws, run = seatbelt

    def compare(*args):
        kind, *operation = args
        native = run(".venv/bin/tiangong-lci-tools", *args)
        python = run(".venv/bin/python", "-m", f"lci_bench.cli_{kind}", "--stage-root", ".", *operation)
        expected = json.loads(python.stdout)
        assert json.loads(native.stdout) == expected
        return expected

    entity = compare("db", "list", "--kind", "flow", "--limit", "2")["results"][0]
    compare("db", "search", "--query", "water", "--kind", "flow", "--limit", "10")
    keys = ("--kind", "flow", "--uuid", entity["uuid"], "--version", entity["version"])
    compare("db", "get", *keys)
    compare("db", "trace-refs", *keys)
    doc = compare("corpus", "list")["documents"][0]["doc_id"]
    compare("corpus", "search", "--query", "production", "--limit", "10")
    compare("corpus", "toc", "--doc-id", doc)
    compare("corpus", "read-page", "--doc-id", doc, "--page", "1")

    source = ws / "calculation.json"
    source.write_text('{"q":[123456789012345678901,1.2300,1.09e-18,true,"slash/pipe|"]}')
    pointers = [f"/q/{i}" for i in range(5)]
    native = run(".venv/bin/tiangong-lci-tools", "evidence-table", source, *pointers)
    assert "123456789012345678901" in native.stdout
    assert "1.2300" in native.stdout
    assert "slash\\|pipe" not in native.stdout and "slash/pipe\\|" in native.stdout
    table = ws / "checked-table.md"
    table.write_text(native.stdout)
    run(".venv/bin/tiangong-lci-tools", "evidence-table", source, *pointers, "--check", table)
    run(".venv/bin/tiangong-lci-tools", "evidence-table", source, pointers[0], "--check", table, exit_code=1)
    outside = run(".venv/bin/tiangong-lci-tools", "evidence-table", "../.bench_control/run_manifest.json", "/schema", exit_code=1)
    assert "inside the workspace" in outside.stderr
    bad_pages = run(".venv/bin/tiangong-lci-tools", "evidence-pages", "../.bench_control/run_manifest.json", exit_code=1)
    assert "inside the workspace" in bad_pages.stderr


def test_ts_closure_and_projection_parity(seatbelt):
    ws, run = seatbelt
    store = TidasStore(ws / "db")
    flow = next(row for row in store.list_entities(kind="flow", limit=100)
                if store.get("flow", row["uuid"], row["version"])["flowDataSet"]["modellingAndValidation"]["LCIMethod"]["typeOfDataSet"] == "Product flow")
    staging = ws / "staging/parity"
    staging.mkdir()
    candidate = staging / "process.json"
    doc = make_process(PROC_COMP_UUID, "Synthetic inventory", "合成清单", [{
        "@dataSetInternalID": "0", "exchangeDirection": "Output", "meanAmount": "1.00", "unit": "kg",
        "referenceToFlowDataSet": {"@type": "flow data set", "@refObjectId": flow["uuid"], "@version": flow["version"]},
    }])
    candidate.write_text(json.dumps(doc, ensure_ascii=False))
    native = run(".venv/bin/tiangong-lci-tools", "closure", staging, "--json")
    py_closure = check_state_closure(ws / "db", staging, ws / "corpus", flow_only=False)
    assert json.loads(native.stdout)["ok"] == py_closure["ok"] is True
    assert json.loads(native.stdout)["projection"]["process_projections"] == py_closure["projection"]["process_projections"]
    native_proj = run(".venv/bin/tiangong-lci-tools", "projection", staging, "--json")
    expected_proj = {"schema": "lci-bench.public-science-check.v1", "ok": True, "command": "projection",
                     "staged_entity_keys": sorted(py_read_candidates(staging)),
                     **py_projection(ws / "db", py_read_candidates(staging))}
    assert json.loads(native_proj.stdout) == expected_proj
    impact = run(".venv/bin/tiangong-lci-tools", "impact-probe", staging, "--json")
    impact_doc = json.loads(impact.stdout)
    assert impact_doc["ok"] is True and impact_doc["command"] == "impact-probe"

    exchange = doc["processDataSet"]["exchanges"]["exchange"][0]
    exchange["unit"] = "gibibytes"
    exchange["generalComment"] = [{"@xml:lang": "en", "#text": "中文" * 251}]
    doc["processDataSet"]["administrativeInformation"]["publicationAndOwnership"]["common:dataSetVersion"] = "00.00.001"
    candidate.write_text(json.dumps(doc, ensure_ascii=False))
    native = run(".venv/bin/tiangong-lci-tools", "closure", staging, "--json", exit_code=1)
    py_bad = check_state_closure(ws / "db", staging, ws / "corpus", flow_only=False)
    expected = [row["code"] for row in py_bad["issues"]]
    assert sorted(row["code"] for row in json.loads(native.stdout)["issues"]) == sorted(expected)
    assert {"exchange-unit-dimension-mismatch", "en-contains-chinese", "forbidden-dataset-version"} <= set(expected)


def test_ts_flow_validation_and_guardrail_parity(seatbelt):
    ws, run = seatbelt
    source = ws / "flow-spec.json"
    spec = {
        "uuid": "5fd3d991-8df5-4ed2-9a97-42946dc25d46", "flow_type": "Product flow", "cpc_code": "3549", "ref_unit": "kg",
        "base_name": {"zh": "工业硅酸盐", "en": "Industrial silicate"},
        "treatment_standards_routes": {"zh": "工业级", "en": "Industrial grade"},
        "mix_and_location_types": {"zh": "生产混合，厂址", "en": "Production mix, at plant"},
        "general_comment": {"zh": "工具链测试。", "en": "Synthetic test flow."},
    }
    source.write_text(json.dumps(spec, ensure_ascii=False))
    output = ws / "staging/flow-check/flow.json"
    native = run(".venv/bin/tiangong-lci-tools", "flow", "build", "--spec", source, "--output", output)
    assert json.loads(native.stdout)["ok"]
    native_closure = run(".venv/bin/tiangong-lci-tools", "closure", output.parent, exit_code=1)
    assert [row["code"] for row in json.loads(native_closure.stdout)["issues"]] == ["unclosed-new-technosphere-flow"]
    native_flow_only = run(".venv/bin/tiangong-lci-tools", "closure", output.parent, "--flow-only")
    assert json.loads(native_flow_only.stdout)["ok"] is True
    for checks in ("schema,business", "schema,business,references"):
        args = ("validate", output, "--checks", checks)
        native = run(".venv/bin/tiangong-lci-tools", "flow", *args)
        ts_file = json.loads(native.stdout)["files"][0]
        assert ts_file["ok"] is True and ts_file["cli"]["passed"] is True
        assert ts_file["redline_issues"] == []

    for flags, message in ((["--output", "outside.json"], "inside staging"),
                           (["--output", output, "--ef31", "elsewhere.gz"], "selected by the benchmark")):
        result = run(".venv/bin/tiangong-lci-tools", "flow", "build", "--spec", source, *flags, exit_code=1)
        assert message in result.stderr
    assert not (ws / "outside.json").exists()
    guard_doc = json.loads((DOMAIN / "guardrails/flow-guardrails.json").read_text(encoding="utf-8"))
    assert guard_doc["rule_scope"] == "universal_scientific_guardrails_only"
    assert not any(guard_doc.get(k) for k in (
        "banned_generic_waste_prefixes", "banned_generic_waste_uuids",
        "forbidden_held_m3_flows", "poisoned_providers", "excluded_flows",
    ))
    with gzip.open(DOMAIN / "guardrails" / INDEX_NAME, "rt", encoding="utf-8-sig", newline="") as stream:
        ef_flow = next(row["uuid"] for row in csv.DictReader(stream) if row["dataset_type"].rstrip("s") == "flow")
    source.write_text(json.dumps({**spec, "uuid": ef_flow}, ensure_ascii=False))
    blocked = output.parent / "blocked.json"
    common = ("build", "--spec", source, "--output", blocked)
    native = run(".venv/bin/tiangong-lci-tools", "flow", *common, exit_code=1)
    assert "ef31-protected-mutation" in [row["code"] for row in json.loads(native.stdout)["files"][0]["redline_issues"]]
    assert not blocked.exists()


def test_ts_broker_rejects_an_import_digest_mismatch(seatbelt):
    ws, run = seatbelt
    for rel in ("tools/ts/src/references.ts", "tools/ts/src/bench-lca-shim.ts"):
        imported = ws / rel
        original = imported.read_bytes()
        try:
            imported.write_bytes(original + b"\n")
            result = run(".venv/bin/tiangong-lci-tools", "db", "list", exit_code=1)
            assert f"Scientific entry point digest mismatch: {rel}" in result.stderr
        finally:
            imported.write_bytes(original)
