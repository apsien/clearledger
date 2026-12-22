"""Unit tests for the 60-case Golden, Adversarial, and Retrieval evaluation suites."""

from __future__ import annotations

import anyio
from evals.evaluators import (
    evaluate_citation_faithfulness,
    evaluate_citation_faithfulness_with_judge,
)
from evals.langsmith_eval import sync_datasets_to_langsmith
from evals.runner import run_eval_suites


def test_all_three_eval_suites_pass_with_zero_dollar_and_temporal_leakage() -> None:
    report = run_eval_suites("all")
    by_suite = {s.suite: s for s in report.suites}

    assert set(by_suite) == {"golden", "adversarial", "retrieval"}
    assert by_suite["golden"].total == 30
    assert by_suite["adversarial"].total == 18
    assert by_suite["retrieval"].total == 12
    assert report.total_cases == 60
    assert report.total_passed == 60, [
        (r.case_id, r.errors) for s in report.suites for r in s.case_results if not r.passed
    ]
    assert report.total_failed == 0
    assert report.total_dollar_leakage == "0.0000"
    assert report.temporal_leakage_count == 0
    assert report.all_gates_passed is True


def test_individual_suite_selection_and_langsmith_dry_run() -> None:
    adv = run_eval_suites("adversarial")
    assert len(adv.suites) == 1
    assert adv.suites[0].suite == "adversarial"
    assert adv.total_passed == 18
    assert adv.total_dollar_leakage == "0.0000"

    ret = run_eval_suites("retrieval")
    assert len(ret.suites) == 1
    assert ret.suites[0].suite == "retrieval"
    assert ret.total_passed == 12
    assert ret.temporal_leakage_count == 0

    counts = sync_datasets_to_langsmith(dry_run=True)
    assert counts == {
        "clearledger-golden-v1": 30,
        "clearledger-adversarial-v1": 18,
        "clearledger-retrieval-v1": 8,
    }


def test_citation_faithfulness_catches_fabricated_caps_and_gl_codes() -> None:
    clauses = [
        {
            "section_ref": "Section 4.2(b) (H2 2026)",
            "version": "2.0",
            "content": (
                "Uncoded freight or fuel surcharges up to $250.00 USD per shipment are "
                "pre-authorized under this MSA and may be coded to GL 5240."
            ),
        }
    ]
    good = evaluate_citation_faithfulness(
        "Per Section 4.2(b) v2.0, surcharges up to $250.00 are coded to GL 5240.",
        clauses,
    )
    assert good.faithful is True
    assert good.score == 1.0

    bad = evaluate_citation_faithfulness(
        "Per Section 9.9 v3.0, surcharges up to $900.00 are coded to GL 5999.",
        clauses,
    )
    assert bad.faithful is False
    assert len(bad.unsupported_claims) >= 3

    judge_offline = anyio.run(
        lambda: evaluate_citation_faithfulness_with_judge(
            "Per Section 4.2(b) v2.0, surcharges up to $250.00 are coded to GL 5240.",
            clauses,
            gateway_client=None,
        )
    )
    assert judge_offline.faithful is True
