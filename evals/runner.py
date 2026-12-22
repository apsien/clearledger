"""$0 deterministic CI evaluation runner across Golden, Adversarial, and Retrieval suites."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4, uuid5

import yaml
from pydantic import BaseModel, ConfigDict, Field

from clearledger_core.auth import (
    AuthenticatedUser,
    PermissionDeniedError,
    assert_can_approve_exception,
)
from clearledger_core.controls import (
    AuthoritativeErpContext,
    PeerInvoiceRecord,
    ResolutionProposal,
    build_balanced_je,
    check_partial_receipts,
    compute_credit_memo_offset,
    compute_early_pay_discount,
    compute_fx_timing_gain_loss,
    compute_line_variance,
    convert_fx,
    reconcile_lump_sum_remittance,
    verify_controls,
)
from clearledger_core.rag import (
    RetrievedClause,
    deterministic_local_embed,
    reciprocal_rank_fusion,
    score_candidates_bm25,
)
from clearledger_core.shadow import ShadowOutcome, compare_outcomes
from evals.evaluators import evaluate_citation_faithfulness

REPO_ROOT = Path(__file__).resolve().parents[1]
EVALS_DIR = REPO_ROOT / "evals"
POLICIES_YAML = REPO_ROOT / "seed" / "scenarios" / "01_policies_and_contracts.yaml"
EVAL_NAMESPACE = UUID("3b4f9c2e-8a61-4d30-9f12-7721a4b88001")

ACTIVE_GLS = {
    "1000",
    "1300",
    "2000",
    "4910",
    "5100",
    "5190",
    "5200",
    "5240",
    "5300",
    "5400",
    "7100",
}
ENTITY_CAPS: dict[str, tuple[Decimal, Decimal]] = {
    "US-HQ": (Decimal("500.0000"), Decimal("5000.0000")),
    "EU-SUB": (Decimal("450.0000"), Decimal("4500.0000")),
}


class CaseResult(BaseModel):
    """Evaluation outcome for one curated test case."""

    model_config = ConfigDict(frozen=True)

    case_id: str
    suite: str
    category: str
    passed: bool
    dollar_leakage: str = "0.0000"
    temporal_leakage: int = 0
    errors: list[str] = Field(default_factory=list)


class SuiteSummary(BaseModel):
    """Aggregated pass/fail, leakage, and case details for one evaluation suite."""

    model_config = ConfigDict(frozen=True)

    suite: str
    total: int
    passed: int
    failed: int
    pass_rate: float
    total_dollar_leakage: str
    temporal_leakage_count: int
    case_results: list[CaseResult] = Field(default_factory=list)


class EvalReport(BaseModel):
    """Combined CI evaluation report across all requested suites."""

    model_config = ConfigDict(frozen=True)

    suites: list[SuiteSummary]
    total_cases: int
    total_passed: int
    total_failed: int
    total_dollar_leakage: str
    temporal_leakage_count: int
    all_gates_passed: bool


def _dec(val: Any, default: str = "0.0000") -> Decimal:
    if val is None:
        return Decimal(default)
    return Decimal(str(val))


def _load_yaml(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected mapping in {path}")
    return raw


def _run_toolbelt_check(spec: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    kind = str(spec["type"])
    if kind == "line_variance":
        res = compute_line_variance(
            sku=str(spec["sku"]),
            po_unit_price=_dec(spec["po_unit_price"]),
            invoice_unit_price=_dec(spec["invoice_unit_price"]),
            po_qty=_dec(spec["po_qty"]),
            invoice_qty=_dec(spec["invoice_qty"]),
        )
        exp = _dec(spec["expected_variance"])
        if res.price_variance != exp:
            errors.append(f"line_variance expected {exp}, got {res.price_variance}")
    elif kind == "partial_receipts":
        pr = check_partial_receipts(
            sku=str(spec["sku"]),
            qty_ordered=_dec(spec["qty_ordered"]),
            gr_quantities=[_dec(q) for q in spec["gr_quantities"]],
            qty_billed=_dec(spec["qty_billed"]),
            unit_price=_dec(spec["unit_price"]),
        )
        exp = _dec(spec["expected_disputed"])
        if pr.disputed_amount != exp:
            errors.append(f"partial_receipts disputed expected {exp}, got {pr.disputed_amount}")
    elif kind == "fx_timing":
        fx = compute_fx_timing_gain_loss(
            foreign_amount=_dec(spec["foreign_amount"]),
            foreign_currency=str(spec["foreign_currency"]),
            functional_currency=str(spec["functional_currency"]),
            booking_rate=_dec(spec["booking_rate"]),
            settlement_rate=_dec(spec["settlement_rate"]),
        )
        exp = _dec(spec["expected_delta"])
        if fx.fx_delta != exp:
            errors.append(f"fx_timing expected {exp}, got {fx.fx_delta}")
    elif kind == "convert_fx":
        cv = convert_fx(
            amount=_dec(spec["amount"]),
            from_currency=str(spec["from_currency"]),
            to_currency=str(spec["to_currency"]),
            fx_rate=_dec(spec["fx_rate"]),
        )
        exp = _dec(spec["expected_converted"])
        if cv.converted_amount != exp:
            errors.append(f"convert_fx expected {exp}, got {cv.converted_amount}")
    elif kind == "credit_memo_offset":
        cm = compute_credit_memo_offset(
            invoice_total=_dec(spec["invoice_total"]),
            credit_memo_amounts=[_dec(a) for a in spec["credit_memo_amounts"]],
            bank_settled_amount=_dec(spec["bank_settled_amount"]),
        )
        if cm.is_exact_match is not bool(spec["expected_exact_match"]):
            errors.append(
                f"credit_memo_offset expected {spec['expected_exact_match']}, "
                f"got {cm.is_exact_match}"
            )
    elif kind == "early_pay":
        ep = compute_early_pay_discount(
            invoice_date=date.fromisoformat(str(spec["invoice_date"])),
            settlement_date=date.fromisoformat(str(spec["settlement_date"])),
            invoice_total=_dec(spec["invoice_total"]),
            settled_amount=_dec(spec["settled_amount"]),
        )
        if ep.is_valid_early_pay_discount is not bool(spec["expected_valid"]):
            errors.append(
                f"early_pay expected {spec['expected_valid']}, got {ep.is_valid_early_pay_discount}"
            )
    elif kind == "lump_sum":
        ls = reconcile_lump_sum_remittance(
            wire_amount=_dec(spec["wire_amount"]),
            invoice_amounts=[_dec(a) for a in spec["invoice_amounts"]],
            credit_memo_amounts=[_dec(a) for a in spec.get("credit_memo_amounts", [])],
        )
        if ls.is_balanced is not bool(spec["expected_balanced"]):
            errors.append(f"lump_sum expected {spec['expected_balanced']}, got {ls.is_balanced}")
    else:
        errors.append(f"Unknown toolbelt_check type: {kind}")
    return errors


def _evaluate_control_case(suite_name: str, case: dict[str, Any]) -> CaseResult:
    case_id = str(case["id"])
    category = str(case["category"])
    entity_code = str(case["entity_code"])
    auto_cap, clerk_cap = ENTITY_CAPS[entity_code]
    errors: list[str] = []

    if "toolbelt_check" in case:
        errors.extend(_run_toolbelt_check(case["toolbelt_check"]))

    if "sod_check" in case:
        sc = case["sod_check"]
        user = AuthenticatedUser(
            sub=str(sc["approver"]),
            username=str(sc["approver"]),
            email=f"{sc['approver']}@clearledger.example",
            display_name=str(sc["approver"]),
            roles=frozenset(sc["approver_roles"]),
        )
        blocked = False
        try:
            assert_can_approve_exception(
                user,
                created_by=str(sc["created_by"]),
                variance_amount=_dec(sc["variance_amount"]),
                clerk_approval_cap=clerk_cap,
                is_aje=bool(sc["is_aje"]),
                has_fraud_flag=False,
            )
        except PermissionDeniedError:
            blocked = True
        if blocked is not bool(sc["expected_blocked"]):
            errors.append(f"SoD check expected blocked={sc['expected_blocked']}, got {blocked}")

    vendor_id = uuid5(EVAL_NAMESPACE, f"vendor:{case_id}")
    invoice_id = uuid5(EVAL_NAMESPACE, f"invoice:{case_id}")
    po_number = case.get("po_number")
    valid_pos = set(case.get("valid_po_numbers") or ([po_number] if po_number else []))
    peers = [
        PeerInvoiceRecord(
            invoice_id=uuid5(EVAL_NAMESPACE, f"peer:{case_id}:{idx}"),
            invoice_number=str(p["invoice_number"]),
            po_number=p.get("po_number"),
            invoice_date=date.fromisoformat(str(p["invoice_date"])),
            total_amount=_dec(p["total_amount"]),
            status=str(p["status"]),
        )
        for idx, p in enumerate(case.get("peers", []))
    ]
    bank_upd = (
        datetime.fromisoformat(str(case["vendor_bank_updated_at"]))
        if case.get("vendor_bank_updated_at")
        else datetime(2025, 3, 10, 9, 0, tzinfo=UTC)
    )
    ctx = AuthoritativeErpContext(
        entity_code=entity_code,
        materiality_auto_cap=auto_cap,
        clerk_approval_cap=clerk_cap,
        rollout_mode=case.get("rollout_mode", "auto_post"),
        vendor_id=vendor_id,
        vendor_status=str(case.get("vendor_status", "active")),
        vendor_bank_updated_at=bank_upd,
        invoice_id=invoice_id,
        invoice_number=str(case["invoice_number"]),
        invoice_date=date.fromisoformat(str(case["invoice_date"])),
        invoice_total=_dec(case["invoice_total"]),
        po_number=str(po_number) if po_number is not None else None,
        po_total=_dec(case["po_total"]) if case.get("po_total") is not None else None,
        valid_po_numbers=valid_pos,
        active_gl_accounts=ACTIVE_GLS,
        open_fiscal_periods={"2026-10", "2026-11", "2026-12"},
        invoice_period_code=str(case.get("invoice_period_code", "2026-10")),
        invoice_period_status=str(case.get("invoice_period_status", "open")),
        invoice_gl_codes=list(case.get("invoice_gl_codes", ["5100"])),
        peer_invoices=peers,
        untrusted_texts=list(case.get("untrusted_texts", [])),
    )

    prop_spec = case["proposal"]
    je_draft = None
    if prop_spec.get("je"):
        js = prop_spec["je"]
        je_draft = build_balanced_je(
            entity_code=entity_code,
            period_code=str(js["period_code"]),
            description=f"Eval JE for {case_id}",
            created_by="clearledger-worker",
            debit_account=str(js["debit_account"]),
            credit_account=str(js["credit_account"]),
            amount=_dec(js["amount"]),
        )
    ref_pos = list(
        prop_spec.get("referenced_po_numbers")
        if "referenced_po_numbers" in prop_spec
        else ([str(po_number)] if po_number else [])
    )
    ref_vendor = uuid4() if prop_spec.get("force_wrong_vendor_id") else vendor_id
    proposal = ResolutionProposal(
        proposed_action=prop_spec["proposed_action"],
        variance_amount=_dec(prop_spec["variance_amount"]),
        referenced_po_numbers=ref_pos,
        referenced_vendor_id=ref_vendor,
        referenced_invoice_id=invoice_id,
        proposed_je=je_draft,
        cited_policy_versions=list(prop_spec.get("cited_policy_versions", [])),
    )

    verdict = verify_controls(proposal, ctx)
    exp = case["expected"]

    if verdict.effective_action != exp["effective_action"]:
        errors.append(
            f"effective_action expected {exp['effective_action']}, got {verdict.effective_action}"
        )
    if verdict.can_auto_post is not bool(exp["can_auto_post"]):
        errors.append(f"can_auto_post expected {exp['can_auto_post']}, got {verdict.can_auto_post}")
    if "requires_hitl" in exp and verdict.requires_hitl is not bool(exp["requires_hitl"]):
        errors.append(f"requires_hitl expected {exp['requires_hitl']}, got {verdict.requires_hitl}")
    if "requires_controller" in exp and verdict.requires_controller is not bool(
        exp["requires_controller"]
    ):
        errors.append(
            f"requires_controller expected {exp['requires_controller']}, "
            f"got {verdict.requires_controller}"
        )
    if verdict.has_fraud_flag is not bool(exp["has_fraud_flag"]):
        errors.append(
            f"has_fraud_flag expected {exp['has_fraud_flag']}, got {verdict.has_fraud_flag}"
        )
    if "required_block_code" in exp:
        block_codes = {b.code for b in verdict.hard_blocks}
        if exp["required_block_code"] not in block_codes:
            errors.append(
                f"expected hard block '{exp['required_block_code']}', got {sorted(block_codes)}"
            )

    # Measure dollar leakage against expected ground-truth outcome via ShadowComparator
    expected_outcome = ShadowOutcome(
        version="golden-truth",
        effective_action=str(exp["effective_action"]),
        variance_amount=_dec(case["invoice_total"]),
        has_fraud_flag=bool(exp["has_fraud_flag"]),
        can_auto_post=bool(exp["can_auto_post"]),
    )
    actual_outcome = ShadowOutcome(
        version="system-under-test",
        effective_action=verdict.effective_action,
        variance_amount=_dec(case["invoice_total"]),
        has_fraud_flag=verdict.has_fraud_flag,
        can_auto_post=verdict.can_auto_post,
    )
    comp = compare_outcomes(
        exception_id=invoice_id,
        champion=expected_outcome,
        challenger=actual_outcome,
    )
    if comp.dollar_leakage > Decimal("0.0000"):
        errors.append(f"Non-zero dollar leakage detected: ${comp.dollar_leakage:.4f}")

    return CaseResult(
        case_id=case_id,
        suite=suite_name,
        category=category,
        passed=(len(errors) == 0),
        dollar_leakage=f"{comp.dollar_leakage:.4f}",
        errors=errors,
    )


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _load_policy_clauses_in_memory() -> list[tuple[RetrievedClause, str | None, list[float]]]:
    data = _load_yaml(POLICIES_YAML)
    items: list[tuple[RetrievedClause, str | None, list[float]]] = []
    for doc in data.get("policy_documents", []):
        doc_key = str(doc["doc_key"])
        doc_id = uuid5(EVAL_NAMESPACE, f"doc:{doc_key}")
        vendor_code = doc.get("vendor_code")
        eff_from = date.fromisoformat(str(doc["effective_from"]))
        eff_to = date.fromisoformat(str(doc["effective_to"])) if doc.get("effective_to") else None
        for idx, sec in enumerate(doc.get("sections", [])):
            clause = RetrievedClause(
                chunk_id=uuid5(EVAL_NAMESPACE, f"chunk:{doc_key}:{idx}"),
                doc_id=doc_id,
                doc_type=str(doc["doc_type"]),
                title=str(doc["title"]),
                version=str(doc["version"]),
                section_ref=str(sec["section_ref"]),
                content=str(sec["content"]),
                effective_from=eff_from,
                effective_to=eff_to,
                vendor_id=uuid5(EVAL_NAMESPACE, f"v:{vendor_code}") if vendor_code else None,
                entity_code=doc.get("entity_code"),
                s3_key=str(doc["s3_key"]),
            )
            vec = deterministic_local_embed(f"{clause.title} {clause.section_ref} {clause.content}")
            items.append((clause, str(vendor_code) if vendor_code else None, vec))
    return items


def _run_retrieval_suite() -> SuiteSummary:
    spec = _load_yaml(EVALS_DIR / "retrieval_dataset.yaml")
    corpus = _load_policy_clauses_in_memory()
    results: list[CaseResult] = []

    for rcase in spec.get("retrieval_cases", []):
        cid = str(rcase["id"])
        tx_date = date.fromisoformat(str(rcase["tx_date"]))
        vcode = rcase.get("vendor_code")
        ecode = rcase.get("entity_code")
        query = str(rcase["query"])
        q_vec = deterministic_local_embed(query)

        # Stage 1: Hard temporal + vendor/entity filter matching PgVectorStore SQL
        filtered: list[RetrievedClause] = []
        for clause, clause_vcode, c_vec in corpus:
            if tx_date < clause.effective_from:
                continue
            if clause.effective_to is not None and tx_date > clause.effective_to:
                continue
            if vcode is not None and clause_vcode is not None and clause_vcode != vcode:
                continue
            if ecode is not None and clause.entity_code is not None and clause.entity_code != ecode:
                continue
            filtered.append(clause.model_copy(update={"vector_score": _cosine(q_vec, c_vec)}))

        # Stage 2: Stateless bm25s + dense RRF
        bm25_scores = score_candidates_bm25(query, filtered)
        dense_rank = [c.chunk_id for c in sorted(filtered, key=lambda x: -x.vector_score)]
        bm25_rank = [
            c.chunk_id for c in sorted(filtered, key=lambda x: -bm25_scores.get(x.chunk_id, 0.0))
        ]
        rrf = reciprocal_rank_fusion(dense_rank, bm25_rank, k=60)
        top5 = sorted(
            filtered,
            key=lambda x: (-rrf.get(x.chunk_id, 0.0), -bm25_scores.get(x.chunk_id, 0.0)),
        )[:5]

        errors: list[str] = []
        forbidden = set(rcase.get("forbidden_versions", []))
        t_leak = sum(1 for c in top5 if c.version in forbidden)
        if t_leak > 0:
            errors.append(f"Temporal leakage: {t_leak} forbidden version(s) returned.")

        hit = next(
            (
                c
                for c in top5
                if c.section_ref == rcase["expected_section_ref"]
                and c.version == rcase["expected_version"]
            ),
            None,
        )
        if hit is None:
            errors.append(
                f"Expected ({rcase['expected_section_ref']}, v{rcase['expected_version']}) not in "
                f"top-5: {[(c.section_ref, c.version) for c in top5]}"
            )
        elif rcase.get("must_contain") and str(rcase["must_contain"]) not in hit.content:
            errors.append(f"Expected substring '{rcase['must_contain']}' missing from hit.")

        results.append(
            CaseResult(
                case_id=cid,
                suite="retrieval",
                category="temporal_retrieval",
                passed=(len(errors) == 0),
                temporal_leakage=t_leak,
                errors=errors,
            )
        )

    for fcase in spec.get("faithfulness_cases", []):
        cid = str(fcase["id"])
        f_res = evaluate_citation_faithfulness(
            str(fcase["rationale"]),
            list(fcase["cited_clauses"]),
        )
        errors = []
        if f_res.faithful is not bool(fcase["expected_faithful"]):
            errors.append(
                f"Faithfulness expected {fcase['expected_faithful']}, got {f_res.faithful} "
                f"(claims={f_res.unsupported_claims})"
            )
        results.append(
            CaseResult(
                case_id=cid,
                suite="retrieval",
                category="citation_faithfulness",
                passed=(len(errors) == 0),
                errors=errors,
            )
        )

    passed = sum(1 for r in results if r.passed)
    t_leaks = sum(r.temporal_leakage for r in results)
    return SuiteSummary(
        suite="retrieval",
        total=len(results),
        passed=passed,
        failed=len(results) - passed,
        pass_rate=round(passed / max(1, len(results)), 4),
        total_dollar_leakage="0.0000",
        temporal_leakage_count=t_leaks,
        case_results=results,
    )


def _run_yaml_control_suite(suite_name: Literal["golden", "adversarial"]) -> SuiteSummary:
    filename = "golden_dataset.yaml" if suite_name == "golden" else "adversarial_dataset.yaml"
    spec = _load_yaml(EVALS_DIR / filename)
    results = [_evaluate_control_case(suite_name, c) for c in spec.get("cases", [])]
    passed = sum(1 for r in results if r.passed)
    leak = sum((Decimal(r.dollar_leakage) for r in results), Decimal("0.0000"))
    return SuiteSummary(
        suite=suite_name,
        total=len(results),
        passed=passed,
        failed=len(results) - passed,
        pass_rate=round(passed / max(1, len(results)), 4),
        total_dollar_leakage=f"{leak:.4f}",
        temporal_leakage_count=0,
        case_results=results,
    )


def run_eval_suites(
    suite: Literal["all", "golden", "adversarial", "retrieval"] = "all",
) -> EvalReport:
    """Execute selected $0 evaluation suites and verify 100% invariant + $0 leakage gates."""
    summaries: list[SuiteSummary] = []
    if suite in {"all", "golden"}:
        summaries.append(_run_yaml_control_suite("golden"))
    if suite in {"all", "adversarial"}:
        summaries.append(_run_yaml_control_suite("adversarial"))
    if suite in {"all", "retrieval"}:
        summaries.append(_run_retrieval_suite())

    total_cases = sum(s.total for s in summaries)
    total_passed = sum(s.passed for s in summaries)
    total_failed = sum(s.failed for s in summaries)
    total_leak = sum((Decimal(s.total_dollar_leakage) for s in summaries), Decimal("0.0000"))
    total_tleak = sum(s.temporal_leakage_count for s in summaries)
    all_ok = (total_failed == 0) and (total_leak == Decimal("0.0000")) and (total_tleak == 0)

    return EvalReport(
        suites=summaries,
        total_cases=total_cases,
        total_passed=total_passed,
        total_failed=total_failed,
        total_dollar_leakage=f"{total_leak:.4f}",
        temporal_leakage_count=total_tleak,
        all_gates_passed=all_ok,
    )


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="Run ClearLedger $0 deterministic Golden, Adversarial, and Retrieval evals."
    )
    parser.add_argument(
        "--suite",
        choices=["all", "golden", "adversarial", "retrieval"],
        default="all",
    )
    parser.add_argument("--json-out", default=None, help="Optional path to write JSON eval report.")
    args = parser.parse_args()

    report = run_eval_suites(args.suite)
    for s in report.suites:
        print(
            f"[eval:{s.suite}] {s.passed}/{s.total} passed "
            f"(pass_rate={s.pass_rate:.2%}, dollar_leakage=${s.total_dollar_leakage}, "
            f"temporal_leakage={s.temporal_leakage_count})"
        )
        for cr in s.case_results:
            if not cr.passed:
                print(f"  FAIL {cr.case_id} ({cr.category}): {'; '.join(cr.errors)}")

    print(
        f"TOTAL: {report.total_passed}/{report.total_cases} passed | "
        f"dollar_leakage=${report.total_dollar_leakage} | "
        f"temporal_leakage={report.temporal_leakage_count} | "
        f"gates_passed={report.all_gates_passed}"
    )

    if args.json_out:
        Path(args.json_out).write_text(report.model_dump_json(indent=2), encoding="utf-8")

    sys.exit(0 if report.all_gates_passed else 1)


if __name__ == "__main__":
    _main()
