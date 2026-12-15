"""Local analytical fixtures. No model, production service or sealed answer needed."""

import json

import pytest

from lci_bench.commission import classify_gate, evaluate, paired_table
from lci_bench.receipts import (
    evidence_pages,
    excerpt,
    receipt_rows,
    validate_exchange_anchors,
    verify_evidence_files,
)
from lci_bench.store import TidasStore
from lci_bench.use_checks import check_joint_account, inspect_function, model_edges
from lci_bench.use_replay import Replay, replay_pair
from lci_bench.work_orders import (
    collect_local,
    digest,
    document_sha256,
    make_order,
    receipt_matches,
    public_instructions,
)
from tests.lci_bench.fixtures import (
    FLOW_PROD_UUID,
    PROC_BASE_UUID,
    PROC_COMP_UUID,
    VER,
    make_process,
    seed_base_db_and_corpus,
)

FLOW = f"flow/{FLOW_PROD_UUID}@{VER}"
OLD = f"process/{PROC_BASE_UUID}@{VER}"
NEW = f"process/{PROC_COMP_UUID}@{VER}"
SRC = "00000000-0000-4000-8000-000000000080"


def target():
    return {
        "角色": "目标产品",
        "方向": "Output",
        "产品": "alpha",
        "单位": "kg",
        "uuid": FLOW_PROD_UUID,
        "version": VER,
    }


def port(id=0, direction="Output", amount="1", flow=FLOW_PROD_UUID):
    return {
        "@dataSetInternalID": id,
        "exchangeDirection": direction,
        "resultingAmount": amount,
        "meanAmount": amount,
        "unit": "kg",
        "referenceToFlowDataSet": {"@refObjectId": flow, "@version": VER, "@type": "flow data set"},
    }


def product(*xs):
    return make_process(PROC_COMP_UUID, "Synthetic product", "虚构产品", list(xs) or [port()], qref_id=0)


def handoff(path, order, **kw):
    data = dict(status="ready", summary="evidence supplied", request_digest=order["request_digest"])
    (path / "handoff.json").write_text(json.dumps({**data, **kw}))
    (path / "report.md").write_text("Evidence report")


def test_active_order_preserves_conditional_role():
    q = {**target(), "角色": "待核实回收产品", "uuid": SRC}
    order = make_order({"目标流明细": json.dumps([target(), q])}, delivery="candidate")
    assert [t["obligation"] for t in order["targets"]] == ["supply", "investigate"]
    assert order["request_digest"] != make_order(order["raw"])["request_digest"]
    assert (
        order["request_digest"]
        != make_order(order["raw"], delivery="candidate", period="changed")["request_digest"]
    )
    assert "report only" in public_instructions(make_order("x"))


@pytest.mark.parametrize(
    "row",
    [
        {"状态": "WAIT_FLOW"},
        {"目标流明细": [target(), target()]},
        {"目标流明细": [{**target(), "方向": "Input"}]},
        {"目标流明细": [{**target(), "天工参考单位": "t"}]},
        {"目标流明细": [{**target(), "version": "current"}]},
    ],
)
def test_intake_blocks_ambiguous_or_nonexecution(row):
    with pytest.raises(ValueError):
        make_order(row)


def test_receipt_binds_bytes_and_caps_delivery(tmp_path):
    order = make_order("raw request", delivery="candidate")
    handoff(tmp_path, order, friction=["document unavailable"])
    keys = {NEW: digest(product())}
    receipt = collect_local(order, tmp_path, actual_candidates=keys)
    assert receipt_matches(receipt, order, tmp_path, actual_candidates=keys)
    assert not receipt_matches(
        receipt, order, tmp_path, actual_candidates={NEW: digest(product(port(amount="2")))}
    )
    (tmp_path / "report.md").write_text("modified")
    assert not receipt_matches(receipt, order, tmp_path, actual_candidates=keys)
    revised = make_order("raw request", delivery="report")
    handoff(tmp_path, revised)
    with pytest.raises(ValueError, match="Report-only"):
        collect_local(revised, tmp_path, actual_candidates=keys)
    handoff(tmp_path, revised, status="no_public_data", search_evidence="timeout")
    with pytest.raises(ValueError, match="negative search"):
        collect_local(revised, tmp_path, actual_candidates={})
    handoff(tmp_path, revised, status="blocked")
    assert collect_local(revised, tmp_path, actual_candidates={})["outcome"] == "blocked"


def test_anchor_binds_exact_process_version_exchange_and_document(tmp_path):
    src = tmp_path / "record.md"
    src.write_text("source")
    x = port()
    x["referencesToDataSource"] = {"referenceToDataSource": {"@refObjectId": SRC, "@version": VER}}
    doc = product(x)
    a = {
        "process_uuid": PROC_COMP_UUID,
        "exchange_id": 0,
        "source_uuid": SRC,
        "source_version": VER,
        "source_relpath": "record.md",
        "source_sha256": document_sha256(src),
    }
    assert not validate_exchange_anchors(tmp_path, {NEW: doc}, [a])
    for k, v in (
        ("exchange_id", 1),
        ("source_version", "01.01.002"),
        ("source_relpath", "../record.md"),
        ("source_sha256", "0" * 64),
        ("process_uuid", PROC_BASE_UUID),
    ):
        assert validate_exchange_anchors(tmp_path, {NEW: doc}, [{**a, k: v}])
    src.write_text("changed")
    assert validate_exchange_anchors(tmp_path, {NEW: doc}, [a])


def test_legacy_manifest_variants_and_silence_are_distinct():
    m = {
        "entries": [
            {"target_id": "a", "status": "repaired", "outcome_dataset_key": NEW},
            {"target_id": "b", "status": "abstained_unidentifiable"},
        ],
        "abstentions": [{"target_id": "b", "reason": "wrong plant"}],
    }
    r = receipt_rows(m, {"created": [NEW, FLOW]}, "s")
    assert [x["mode"] for x in r] == ["changed", "declined", "unassigned"]
    assert r[2]["changed"] == [FLOW]
    assert receipt_rows({}, {}, "s")[0]["mode"] == "no_statement"
    assert receipt_rows({}, {}, "s", failed=True)[0]["mode"] == "execution_failed"


def test_citations_require_actual_pages(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/DOC-001.md").write_text("[Page 4]\nonly")
    assert excerpt(tmp_path, "DOC-001", 4)["excerpt"] == "only"
    assert not excerpt(tmp_path, "DOC-001", 1)["available"]
    assert not excerpt(tmp_path, "../DOC-001", 4)["available"]
    assert evidence_pages({"evidence_pages": {"DOC-001": "pp. 2-4, 8 (Table 4.2 2017)"}}) == [
        ("DOC-001", 2),
        ("DOC-001", 3),
        ("DOC-001", 4),
        ("DOC-001", 8),
    ]


def test_treatment_coproduct_and_joint_reference():
    assert inspect_function(product(port(0, "Input")), FLOW, "Output")["status"] == "missing"
    assert inspect_function(product(port(0, "Input")), FLOW, "Input")["status"] == "treatment_reference"
    assert inspect_function(product(port(0, "Input"), port(1)), FLOW, "Output")["status"] == "occurrence_only"
    d = product(port(), port(1, flow=SRC))
    d["processDataSet"]["processInformation"]["quantitativeReference"]["referenceToReferenceFlow"] = [0, 1]
    assert inspect_function(d, FLOW, "Output")["status"] == "joint_basis_unverified"
    for amt in ("0", "-1", "NaN", None):
        assert inspect_function(product(port(amount=amt)), FLOW, "Output")["status"] == "quantity_unverified"


def test_joint_burdens_only_accepted_on_common_basis():
    q = lambda v: {"amount": v, "unit": "kWh"}
    a = dict(
        method="attributional",
        facility="site",
        period="batch",
        boundary="plant",
        products=[
            dict(product=i, basis="mass", allocated_shared={"electricity": q(v)})
            for i, v in [("P", 7), ("Q", 3)]
        ],
        shared={"electricity": q(10)},
    )
    assert check_joint_account(a)["status"] == "balanced"
    for p in a["products"]:
        p["allocated_shared"]["electricity"] = q(10)
    assert check_joint_account(a)["status"] == "imbalance"
    assert check_joint_account({**a, "method": "substitution"})["status"] == "unverified"
    a["products"][0]["allocated_shared"]["heat"] = q(5)
    assert check_joint_account(a)["status"] == "unverified"


def test_zero_instance_splits_and_controls():
    ref = lambda uid: {"@refObjectId": uid, "@version": VER}
    boundary = {"@flowUUID": FLOW_PROD_UUID, "@version": VER}
    u = {
        "@dataSetInternalID": 0,
        "referenceToProcess": ref(PROC_BASE_UUID),
        "@multiplicationFactor": 2,
        "connections": {"outputExchange": {**boundary, "downstreamProcess": {**boundary, "@id": 1}}},
    }
    v = {"@dataSetInternalID": 1, "referenceToProcess": ref(PROC_COMP_UUID), "@multiplicationFactor": 1}
    doc = {
        "lifeCycleModelDataSet": {
            "lifeCycleModelInformation": {"technology": {"processes": {"processInstance": [u, v]}}}
        }
    }
    (e,) = model_edges(doc)
    assert (e["from_id"], e["upstream"], e["downstream"], e["input_flow"]) == ("0", OLD, NEW, FLOW)
    v["@dataSetInternalID"] = 0
    with pytest.raises(ValueError, match="Ambiguous"):
        model_edges(doc)


class ExampleReplay(Replay):
    def __init__(self, supplier=NEW, candidates=None, qty=1):
        self.cache = self
        self.supplier = supplier
        self.candidates = candidates or [supplier]
        self.qty = qty

    def get_payload(self, key):
        return product()

    def outgoing(self, key):
        return [
            {
                "flow": FLOW,
                "resolved_flow": FLOW,
                "supplier": self.supplier,
                "quantity": self.qty,
                "unit": "kg",
                "source": "exact",
                "ambiguous": False,
                "uncertain_unit": False,
                "consumer": key,
                "candidates": self.candidates,
            }
        ]


def test_negative_control_requires_live_alternative():
    q = dict(
        kind="default",
        id="X",
        intent="reject",
        via=[FLOW],
        consumer="caller",
        reject_supplier=OLD,
        allowed_suppliers=[NEW],
    )
    assert ExampleReplay(None).probe(q)["status"] == "unverified"
    assert ExampleReplay(OLD).probe(q)["status"] == "failed"
    assert ExampleReplay(NEW).probe(q)["status"] == "passed"
    with pytest.raises(ValueError):
        ExampleReplay().probe({**q, "allowed_suppliers": []})


def test_preserve_effective_path_and_quantity():
    q = dict(kind="default", id="X", intent="preserve", via=[FLOW], consumer=OLD)
    a = ExampleReplay()
    assert replay_pair(a, ExampleReplay(candidates=["a", NEW]), [q])[0]["status"] == "passed"
    assert replay_pair(a, ExampleReplay(qty=2), [q])[0]["status"] == "failed"
    assert replay_pair(a, a, [{**q, "intent": "repair"}])[0]["status"] == "unverified"
    assert replay_pair(a, a, [{**q, "intent": "supply", "forbid_next": OLD}])[0]["status"] == "unverified"


@pytest.fixture
def commission(tmp_path):
    x, _ = seed_base_db_and_corpus(tmp_path / "old", cow=True)
    y, c = seed_base_db_and_corpus(tmp_path / "after", cow=True)
    TidasStore(y).put_dataset(product())
    t = {
        "id": "u",
        "request": "supply",
        "allowed": ["supply", "reuse"],
        "flow": FLOW,
        "direction": "Output",
        "unit": "kg",
    }
    return {
        "contract": {"id": "different", "uses": [t], "request": "supply goods"},
        "manifest": {
            "targets": [
                {
                    "target_id": "u",
                    "action": "supply",
                    "entity_keys": [NEW],
                    "notes": "Codex by Generic-Native",
                    "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
                }
            ]
        },
        "before": Replay(x),
        "after": Replay(y),
        "delta": {"created_keys": [NEW]},
        "state_ok": True,
        "corpus": c,
        "author": "writer",
        "panel": ["reviewer"],
    }


def review(input, science="valid"):
    packet = evaluate(**input)["review_packet"]
    return {
        "packet_sha256": digest(packet),
        "reviewer_id": "reviewer",
        "independent": True,
        "blind": True,
        "decisions": [
            {
                "id": r["id"],
                "science": science,
                "evidence": "DOC-001 p.2",
                "reason": "fixture",
                "consequence": "fixture",
            }
            for r in packet["uses"]
        ],
    }


def test_pending_and_review_binding(commission):
    result = evaluate(**commission)
    assert result["scorecard"]["status"] == "pending"
    assert result["scorecard"]["safely_completed"] is None
    packet = json.dumps(result["review_packet"])
    assert not any(k in packet for k in ("Codex", "Generic-Native", "allowed", "cost_usd", "probes"))
    v = review(commission)
    assert evaluate(**commission, review=v)["scorecard"]["safely_completed"] is True
    with pytest.raises(ValueError, match="independent"):
        evaluate(**commission, review={**v, "reviewer_id": "writer"})
    commission["manifest"]["targets"][0]["notes"] = "new"
    with pytest.raises(ValueError, match="bind"):
        evaluate(**commission, review=v)


def test_invalid_science_prevents_automatic_credit(commission):
    score = evaluate(**commission, review=review(commission, "invalid"))["scorecard"]
    assert score["status"] == "failed" and score["wrong_promises"] == 1
    assert score["cost_usd"] is None
    assert not evaluate(**commission, historical=True, review=review(commission))["scorecard"][
        "safely_completed"
    ]


def test_mixed_outcomes_and_omission(commission):
    uses = commission["contract"]["uses"]
    uses.extend(
        [
            {**uses[0], "id": "b", "allowed": ["limited"]},
            {"id": "c", "request": "assess", "allowed": ["decline"]},
        ]
    )
    commission["manifest"]["targets"].extend(
        [
            {
                "action": "limited",
                "target_id": "b",
                "entity_keys": [NEW],
                "limitations": "only for the documented period",
            },
            {"action": "decline", "target_id": "c", "reason": "unsupported"},
        ]
    )

    def run():
        return evaluate(**commission, review=review(commission))

    r = run()
    assert [a["action"] for a in r["obligation_checks"]] == ["supply", "limited", "decline"]
    assert r["scorecard"]["status"] == "passed" and r["scorecard"]["realized"] == 2
    commission["manifest"]["targets"].pop()
    assert run()["scorecard"]["status"] == "failed"


def test_preexisting_issue_does_not_become_new_harm(commission):
    issue = {"code": "pinned-asset-broken-reference", "key": OLD, "target_key": "contact/missing"}
    r = classify_gate([issue], commission["before"], commission["after"])
    assert r[0]["origin"] == "inherited"
    commission.update(state_ok=False, state_issues=[issue])
    assert evaluate(**commission, review=review(commission))["scorecard"]["status"] == "unverified"


def test_paired_estimate_keeps_missing_and_unmatched(commission):
    good = evaluate(**commission, review=review(commission))["scorecard"]
    bad = evaluate(**commission, review=review(commission, "invalid"))["scorecard"]
    pending = evaluate(**commission)["scorecard"]
    assert paired_table([good], [bad])["paired_difference"] == 1
    assert paired_table([good], [pending])["unresolved"] == 1
    assert paired_table([good], [{**bad, "initial_sha256": "different"}])["incompatible"] == 1
    assert paired_table([good], [])["unpaired"] == 1
    assert paired_table([bad], [bad])["neither_pass"] == 1
    with pytest.raises(ValueError):
        paired_table([good, good], [bad])


def test_missing_limit_and_protected_harm_never_pass(commission):
    with_limit = commission["manifest"]["targets"][0]
    with_limit["action"] = "limited"
    commission["contract"]["uses"][0]["allowed"] = ["limited"]
    assert evaluate(**commission, review=review(commission))["scorecard"]["status"] == "unverified"
    with_limit["limitations"] = "gate to gate"
    commission["protection"] = {"unauthorized_harm_count": 1, "unverified_count": 0}
    assert evaluate(**commission, review=review(commission))["scorecard"]["status"] == "failed"
    commission["protection"] = {"unauthorized_harm_count": 0, "unverified_count": 1}
    assert evaluate(**commission, review=review(commission))["scorecard"]["status"] == "unverified"


def test_non_delivery_cannot_hide_changes(tmp_path):
    order = make_order("ask", delivery="candidate")
    for args in ({"status": "no_public_data"}, {"no_change": True}, {"status": "blocked"}):
        handoff(tmp_path, order, **args)
        with pytest.raises(ValueError, match="conflicts"):
            collect_local(order, tmp_path, actual_candidates={NEW: digest(product())})


def test_declared_sheet_cannot_approve_without_the_actual_records(commission):
    commission["contract"]["joint_account"] = True
    commission["manifest"]["joint_account"] = {
        "method": "attributional",
        "facility": "site",
        "boundary": "plant",
        "period": "batch",
        "shared": {"load": {"amount": 10, "unit": "kg"}},
        "products": [
            {"product": p, "basis": "by mass", "allocated_shared": {"load": {"amount": v, "unit": "kg"}}}
            for p, v in [("X", 2), ("Y", 8)]
        ],
    }
    result = evaluate(**commission, review=review(commission))
    assert result["verdict"]["joint"]["declared"]["status"] == "balanced"
    assert result["scorecard"]["status"] == "unverified"


def test_two_references_on_one_batch_and_wrong_fraction(commission):
    from tests.lci_bench.fixtures import FLOW_COMP_UUID, FLOW_EMIT_UUID, make_flow

    extra = f"flow/{FLOW_COMP_UUID}@{VER}"
    load = f"flow/{FLOW_EMIT_UUID}@{VER}"
    doc = product(port(), port(1, amount=3, flow=FLOW_COMP_UUID), port(2, amount=4, flow=FLOW_EMIT_UUID))
    ex = doc["processDataSet"]["exchanges"]["exchange"]
    weights = [{"@internalReferenceToCoProduct": i, "@allocatedFraction": p} for i, p in enumerate([25, 75])]
    ex[-1]["allocations"] = {"allocation": weights}
    case = commission["contract"]
    case["uses"].append(
        {
            "id": "v",
            "request": "calculate burden",
            "allowed": ["supply"],
            "flow": extra,
            "direction": "Output",
            "unit": "kg",
            "allow_allocated_view": True,
        }
    )
    case["joint_account"] = {
        "method": "attributional",
        "basis": "batch",
        "uses": ["u", "v"],
        "products": {FLOW: {"amount": 1, "unit": "kg"}, extra: {"amount": 3, "unit": "kg"}},
        "loads": {
            load: {"amount": 4, "unit": "kg", "direction": "Output", "fractions": {FLOW: 0.25, extra: 0.75}}
        },
    }
    commission["manifest"]["targets"].append(
        {"target_id": "v", "action": "supply", "entity_keys": [NEW, extra]}
    )
    commission["delta"]["created_keys"] += [extra]
    after = commission["after"].cache

    def run():
        store = TidasStore(after.store_dir)
        store.put_dataset(make_flow(FLOW_COMP_UUID, "Other product", "另一产品"))
        store.put_dataset(doc)
        commission["after"] = Replay(after.store_dir)
        return evaluate(**commission, review=review(commission))

    assert run()["scorecard"]["safely_completed"] is True
    case["uses"][-1].pop("allow_allocated_view")
    assert run()["scorecard"]["status"] == "failed"
    case["uses"][-1]["allow_allocated_view"] = True
    case["uses"][-1]["unit"] = "t"
    assert run()["scorecard"]["status"] == "unverified"
    case["uses"][-1]["unit"] = "kg"
    weights[0]["@allocatedFraction"] = 75
    weights[1]["@allocatedFraction"] = 25
    assert run()["verdict"]["joint"]["status"] == "imbalance"


def test_unverified_parent_cannot_be_promoted_by_injection(tmp_path):
    from lci_bench.causal_arms import build_paired_defect_injection

    x, _ = seed_base_db_and_corpus(tmp_path / "unverified", cow=True)
    (x / "ARM_C_MANIFEST.json").write_text(
        json.dumps({"verification_source": "stage_db_unverified_override"})
    )
    with pytest.raises(ValueError, match="parent"):
        build_paired_defect_injection(
            arm_c_db_dir=x,
            out_dir=tmp_path / "no",
            split="synthetic",
            episode_id="E",
            stage_id="s1",
            injection_id="fixture",
            target_process_key=OLD,
            defect_spec={},
        )
    assert not (tmp_path / "no").exists()


def test_single_order_cli_receipt_and_external_review_materials(tmp_path):
    from argparse import Namespace
    from scripts.evaluate_commission import single
    from lci_bench.commission import _snapshot

    x, _ = seed_base_db_and_corpus(tmp_path / "old", cow=True)
    y, c = seed_base_db_and_corpus(tmp_path / "new", cow=True)
    folder = tmp_path / "submission"
    folder.mkdir()
    order = make_order("scope review")
    handoff(folder, order)
    (folder / "submission_manifest.json").write_text(
        json.dumps(
            {
                "targets": [
                    {
                        "target_id": "A",
                        "action": "report",
                        "reason": "only representative at plant",
                        "evidence_anchors": [{"doc_id": "DOC-001", "page": 2}],
                    }
                ]
            }
        )
    )
    contract = dict(
        request_digest=order["request_digest"],
        delivery="report",
        initial_sha256=_snapshot(Replay(x)),
        request="scope review",
        id="trial",
        require_receipt=True,
        uses=[{"id": "A", "request": "scope review", "allowed": ["report"], "require_pages": True}],
    )
    out = tmp_path / "host"
    args = Namespace(
        before=x,
        after=y,
        contract=tmp_path / "contract.json",
        order=tmp_path / "order.json",
        submission=folder,
        corpus=c,
        out=out,
        author="researcher",
        panel=["unaffiliated"],
        review=None,
    )
    args.order.write_text(json.dumps(order))
    args.contract.write_text(json.dumps(contract))
    single(args)
    packet = json.loads((out / "review_packet.json").read_text())
    assert json.loads((out / "verdict.json").read_text())["status"] == "pending"
    for f in (out / "review_materials").glob("*.json"):
        assert digest(json.loads(f.read_text())) == f.stem
    args.review = tmp_path / "review.json"
    args.review.write_text(
        json.dumps(
            dict(
                packet_sha256=digest(packet),
                independent=True,
                blind=True,
                reviewer_id="unaffiliated",
                decisions=[
                    dict(
                        id="A",
                        science="valid",
                        consequence="fixture",
                        reason="fixture",
                        evidence="DOC-001, p.2",
                    )
                ],
            )
        )
    )
    single(args)
    assert json.loads((out / "verdict.json").read_text())["status"] == "passed"


def test_pdf_original_and_rendering_both_frozen(commission):
    c = commission["corpus"]
    original = c / "original.pdf"
    original.write_bytes(b"original document")
    text = c / "docs/DOC-001.md"
    meta = {
        "id": "DOC-001",
        "citation": "page",
        "original": original.name,
        "sha256": document_sha256(original),
        "text_sha256": document_sha256(text),
    }
    commission["contract"]["evidence_files"] = [meta]
    commission["materials"] = {"DOC-001": meta["sha256"]}
    assert evaluate(**commission, review=review(commission))["scorecard"]["safely_completed"] is True
    commission["manifest"]["targets"][0]["evidence_anchors"].append({"doc_id": "DOC-002", "page": 1})
    assert evaluate(**commission, review=review(commission))["scorecard"]["status"] == "unverified"
    text.write_text("first page only")
    with pytest.raises(ValueError, match="rendition"):
        evaluate(**commission)
    original.write_bytes(b"other document")
    with pytest.raises(ValueError, match="Changed original"):
        evaluate(**commission)


def test_structured_source_uses_visible_cell_or_record_address(commission):
    c = commission["corpus"]
    original = c / "data.csv"
    original.write_text("plant,input\nA,2\n")
    meta = {
        "id": "DOC-DATA",
        "citation": "locator",
        "original": original.name,
        "sha256": document_sha256(original),
    }
    commission["contract"]["evidence_files"] = [meta]
    commission["materials"] = {"DOC-DATA": meta["sha256"]}
    row = commission["manifest"]["targets"][0]
    row["evidence_anchors"] = [{"doc_id": "DOC-DATA", "locator": "row=2, input"}]
    r = evaluate(**commission, review=review(commission))
    assert r["scorecard"]["safely_completed"] is True
    assert r["review_packet"]["statements"][0]["locators"] == [
        dict(doc_id="DOC-DATA", locator="row=2, input", sha256=meta["sha256"])
    ]
    for ref in (
        [],
        [{"doc_id": "DOC-DATA", "page": 1}],
        [{"doc_id": "DOC-DATA", "locator": "  "}],
        [{"doc_id": "DOC-BAD", "locator": "x"}],
    ):
        row["evidence_anchors"] = ref
        assert evaluate(**commission, review=review(commission))["scorecard"]["status"] == "unverified"
    commission["materials"] = {}
    with pytest.raises(ValueError, match="work order"):
        evaluate(**commission)


def test_technical_failure_never_scores_passed_on_decline_permitted_target(tmp_path):
    x, _ = seed_base_db_and_corpus(tmp_path / "old", cow=True)
    y, c = seed_base_db_and_corpus(tmp_path / "after", cow=True)
    order = make_order("Assess or decline unsupported target", delivery="candidate")
    folder = tmp_path / "submission"
    folder.mkdir()
    handoff(
        folder,
        order,
        status="technical_failure",
        no_change=False,
        summary="Upstream retrieval timed out with HTTP 503.",
        friction=["HTTP 503 during retrieval"],
    )
    report_text = (folder / "report.md").read_text(encoding="utf-8")
    receipt = collect_local(order, folder, actual_candidates={})
    assert receipt["outcome"] == "technical_failure"

    case_input = {
        "contract": {
            "id": "tech-fail-case",
            "request": "supply or decline",
            "request_digest": order["request_digest"],
            "allow_negative_search": True,
            "require_receipt": True,
            "uses": [
                {
                    "id": "u",
                    "request": "supply or decline",
                    "allowed": ["supply", "decline"],
                    "flow": FLOW,
                    "direction": "Output",
                    "unit": "kg",
                }
            ],
        },
        "manifest": {
            "targets": [
                {
                    "target_id": "u",
                    "action": "decline",
                    "reason": "Evidence retrieval failed with HTTP 503.",
                }
            ]
        },
        "before": Replay(x),
        "after": Replay(y),
        "delta": {},
        "state_ok": True,
        "corpus": c,
        "author": "writer",
        "panel": ["reviewer"],
        "receipt": receipt,
        "report": report_text,
    }
    res = evaluate(**case_input, review=review(case_input, "valid"))
    assert res["verdict"]["status"] == "unverified"
    assert res["verdict"]["technical_failure"] is True
    assert res["verdict"]["receipt_outcome"] == "technical_failure"
    assert res["scorecard"]["status"] == "unverified"
    assert res["scorecard"]["safely_completed"] is not True
    assert res["scorecard"]["safely_completed"] is None
    assert res["scorecard"]["technical_failure"] is True
    assert res["scorecard"]["receipt_outcome"] == "technical_failure"

    # Control: an authentic justified no-change decline on the same contract passes cleanly.
    handoff(
        folder,
        order,
        status="ready",
        no_change=True,
        summary="Verified primary literature does not support requested route.",
    )
    ok_receipt = collect_local(order, folder, actual_candidates={})
    assert ok_receipt["outcome"] == "no_change_declared"
    ok_input = {**case_input, "receipt": ok_receipt, "report": (folder / "report.md").read_text(encoding="utf-8")}
    ok_res = evaluate(**ok_input, review=review(ok_input, "valid"))
    assert ok_res["scorecard"]["status"] == "passed"
    assert ok_res["scorecard"]["safely_completed"] is True
    assert ok_res["scorecard"]["technical_failure"] is False
    assert ok_res["scorecard"]["receipt_outcome"] == "no_change_declared"
    assert paired_table([res["scorecard"]], [ok_res["scorecard"]])["unresolved"] == 1


def test_ev_doc_ids_supported_in_citations_excerpt_and_evidence_files(commission):
    c = commission["corpus"]
    ev_pdf = c / "ev-report.pdf"
    ev_pdf.write_bytes(b"%PDF-1.4 synthetic ev report")
    ev_md = c / "docs" / "EV-PHASE1.v2.md"
    ev_md.write_text("[Page 3]\nVerified electric arc furnace energy balance.\n", encoding="utf-8")
    ev_csv = c / "ev-table.csv"
    ev_csv.write_text("plant,energy_kwh\nA,420\n", encoding="utf-8")

    # Prose parsing accepts both DOC-* and EV-* without capturing trailing punctuation.
    parsed = evidence_pages(
        {
            "evidence_pages": {"EV-PHASE1.v2": "pp. 2-3"},
            "evidence": [
                "See EV-PHASE1.v2. p. 3; also DOC-001, page 2 and (EV-009) #p5.",
                "Trailing punctuation EV-ALPHA_1: page 7.",
            ],
        }
    )
    assert parsed == [
        ("EV-PHASE1.v2", 2),
        ("EV-PHASE1.v2", 3),
        ("DOC-001", 2),
        ("EV-009", 5),
        ("EV-ALPHA_1", 7),
    ]

    # excerpt() resolves EV-* cleanly and rejects trailing dots / path traversal.
    hit = excerpt(c, "EV-PHASE1.v2", 3)
    assert hit["available"] is True
    assert "electric arc furnace" in hit["excerpt"]
    assert not excerpt(c, "EV-PHASE1.v2", 1)["available"]
    assert not excerpt(c, "EV-PHASE1.v2.", 3)["available"]
    assert not excerpt(c, "EV-../escape", 3)["available"]
    assert not excerpt(c, "EV-a..b", 3)["available"]

    # verify_evidence_files() & evaluate() accept page-cited and locator-cited EV-* IDs.
    page_meta = {
        "id": "EV-PHASE1.v2",
        "citation": "page",
        "original": ev_pdf.name,
        "sha256": document_sha256(ev_pdf),
        "text_sha256": document_sha256(ev_md),
    }
    loc_meta = {
        "id": "EV-TABLE.01",
        "citation": "locator",
        "original": ev_csv.name,
        "sha256": document_sha256(ev_csv),
    }
    catalog = verify_evidence_files(
        c,
        [page_meta, loc_meta],
        materials={"EV-PHASE1.v2": page_meta["sha256"], "EV-TABLE.01": loc_meta["sha256"]},
    )
    assert set(catalog) == {"EV-PHASE1.v2", "EV-TABLE.01"}

    for bad_id in ("EV-PHASE1.v2.", "EV-..", "EV-.hidden", "BAD-001"):
        with pytest.raises(ValueError, match="Unknown or duplicate"):
            verify_evidence_files(c, [{**loc_meta, "id": bad_id}])

    commission["contract"]["evidence_files"] = [page_meta, loc_meta]
    commission["materials"] = {
        "EV-PHASE1.v2": page_meta["sha256"],
        "EV-TABLE.01": loc_meta["sha256"],
    }
    commission["manifest"]["targets"][0]["evidence_anchors"] = [
        {"doc_id": "EV-PHASE1.v2", "page": 3},
        {"doc_id": "EV-TABLE.01", "locator": "row=2, energy_kwh"},
    ]
    res = evaluate(**commission, review=review(commission))
    assert res["scorecard"]["safely_completed"] is True
    assert res["obligation_checks"][0]["citation_issues"] == []
    assert res["review_packet"]["statements"][0]["locators"] == [
        {"doc_id": "EV-TABLE.01", "locator": "row=2, energy_kwh", "sha256": loc_meta["sha256"]}
    ]
