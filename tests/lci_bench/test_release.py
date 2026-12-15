"""Release and review checks on temporary host-only data. No agent calls."""

from collections import Counter
import json
import pytest

from lci_bench.work_orders import make_order, digest
from lci_bench.release import assess_bank, build_folder, plan_matrix, inventory, QUESTIONS
from scripts.plan_workbench_release import validate_pairing
from lci_bench.use_replay import Replay, replay_pair
from tests.lci_bench.test_commission import (
    product,
    port,
    FLOW,
    NEW,
    OLD,
    SRC,
    VER,
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
)


def proposal(key="TEST-1", family="one"):
    base = digest({"example": "A"})
    paper = digest("document")
    order = make_order("request", materials={"paper": paper})
    return dict(
        id=key,
        category="production",
        family=family,
        lineage=["site:" + family],
        author="author",
        development=False,
        missing=[],
        controls_verified=True,
        order=order,
        initial={"state_sha256": base},
        evidence=[{"id": "DOC-A", "sha256": paper, "cleared": True}],
        contract=dict(
            id=key,
            request="request",
            request_digest=order["request_digest"],
            delivery="report",
            require_receipt=True,
            initial_sha256=base,
            uses=[{"id": "A", "allowed": ["report"], "request": "estimate datum"}],
        ),
        notes="check",
        facts={"data": 123},
        errors=["wrong unit"],
    )


def bank(tmp_path, **kwargs):
    opts = dict(
        method_sha256=digest("method"),
        evaluator_sha256=digest("evaluation"),
        excluded_lineage=[],
        reviewers=["peer", "author"],
    )
    return assess_bank(tmp_path, **{**opts, **kwargs})


def test_signed_case_is_local_and_does_not_authorize(tmp_path):
    item = proposal()
    build_folder(tmp_path, item)
    result = bank(tmp_path)[0]
    assert not result["eligible"]
    key = result["id"]
    checks = dict(
        inputs={
            key: {
                "state_sha256": item["initial"]["state_sha256"],
                "material_digests": item["order"]["materials"],
            }
        }
    )
    approval = dict(
        reviewer="peer",
        independent=True,
        binding=result["binding"],
        decision="pass",
        findings={k: "evidence" for k in QUESTIONS},
    )
    permit = dict(**checks, attestations={key: approval})
    approved = bank(tmp_path, **permit)
    assert approved[0]["eligible"]
    assert not bank(tmp_path, **checks, attestations={key: dict(approval, reviewer="author")})[0]["eligible"]
    for opt in (
        {"method_sha256": digest("other")},
        {"evaluator_sha256": digest("other")},
        {"excluded_lineage": ["site:one"]},
    ):
        assert not bank(tmp_path, **permit, **opt)[0]["eligible"]
    slots = plan_matrix(approved, seed="example", method_sha256=digest("method"))
    assert len(slots) == 88 and validate_pairing(slots) == 44 and not any(t["authorized"] for t in slots)
    assert {x["status"] for x in slots} == {"unfilled", "awaiting_authorization"}
    chosen = Counter(x["slot"].split("-")[0] for x in slots if x["mode"] == "guidance")
    assert sorted(chosen.values()) == [6, 6, 6, 6]
    slots[0]["common_inputs"] = digest("different")
    with pytest.raises(ValueError, match="Unbalanced"):
        validate_pairing(slots)


def test_repeated_source_marked_even_if_family_names_differ(tmp_path):
    build_folder(tmp_path, proposal())
    build_folder(tmp_path, proposal("TEST-2", "unrelated"))
    assert all("dependent_candidates" in r["blockers"] for r in bank(tmp_path))


def test_release_detects_public_and_private_drift(tmp_path):
    case = proposal()
    build_folder(tmp_path, case)
    dst = tmp_path / case["id"]
    (dst / "private/scientific_facts.json").write_text("{}")
    with pytest.raises(ValueError, match="Changed case"):
        bank(tmp_path)
    (dst / "public/answer.json").write_text("{}")
    with pytest.raises(ValueError, match="Unexpected"):
        inventory(dst)
    (dst / "public/answer.json").unlink()
    (dst / "public/evidence_index.json").write_text(json.dumps([{"expected": "secret"}]))
    with pytest.raises(ValueError, match="Private"):
        inventory(dst)


def test_no_history_credit_for_an_archived_input_only(tmp_path):
    build_folder(tmp_path, {**proposal(), "category": "maintenance"})
    assert {"unverified_history", "unverified_repair_or_control"} <= set(bank(tmp_path)[0]["blockers"])


class Branches(Replay):
    def __init__(self, doses=(0.6, 0.4), scale=1):
        self.cache = self
        flow = {"@flowUUID": FLOW_PROD_UUID, "@version": VER}

        def item(i, pk, amount):
            return {
                "@dataSetInternalID": i,
                "referenceToProcess": {"@refObjectId": pk, "@version": VER},
                "@multiplicationFactor": amount,
            }

        main = item(0, PROC_BASE_UUID, scale)
        main["connections"] = {
            "outputExchange": dict(flow, downstreamProcess=[dict(flow, **{"@id": j}) for j in (1, 2)])
        }
        nodes = [main, item(1, PROC_COMP_UUID, doses[0] * scale), item(2, SRC, doses[1] * scale)]
        self.model = {
            "lifeCycleModelDataSet": {
                "lifeCycleModelInformation": {"technology": {"processes": {"processInstance": nodes}}}
            }
        }

    def get_payload(self, key):
        if key == "model":
            return self.model
        if key == FLOW:
            return {"ok": True}
        if key == OLD:
            return product()
        return product(port(0, flow=SRC), port(1, direction="Input"))

    def resolve_flow_unit_scale(self, *args, **kwargs):
        return 1, "kg", True


def test_one_to_many_reconciles_once_and_detects_redistribution():
    q = dict(id="A", kind="explicit", consumer=NEW, model="model", flow=FLOW, intent="preserve")
    good = Branches()
    fact = good.probe(q)
    assert (
        fact["status"] == "passed" and fact["supply"] == fact["demand"] == 1 and fact["branch_demand"] == 0.6
    )
    assert replay_pair(good, Branches((0.7, 0.3)), [q])[0]["status"] == "failed"
    assert Branches((0.6, 0.3), scale=1e-13).probe(q)["status"] == "failed"
    assert Branches((0.6, 0.3), scale=1e-13).probe({**q, "atol": 1e-12})["status"] == "passed"
    bad = Branches()
    nodes = bad.model["lifeCycleModelDataSet"]["lifeCycleModelInformation"]["technology"]["processes"][
        "processInstance"
    ]
    nodes[0]["connections"]["outputExchange"]["downstreamProcess"][1]["@version"] = "02.00.000"
    assert bad.probe(q)["status"] == "failed"


def test_unreleased_contract_and_changed_source_never_clear(tmp_path):
    p = proposal()
    p["contract"]["status"] = "screening_only"
    build_folder(tmp_path, p)
    assert "screening_only" in bank(tmp_path)[0]["blockers"]
    p["contract"]["evidence_files"] = [{"id": "OTHER", "sha256": digest("x")}]
    build_folder(tmp_path, p)
    with pytest.raises(ValueError, match="Evidence files"):
        bank(tmp_path)
