"""Fault-isolated read-only shadow runner and shadow-fanout SQS consumer."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from opentelemetry import trace

from clearledger_core.aws import AwsSettings, _build_boto_client
from clearledger_core.db import ReconciliationException
from clearledger_core.shadow import (
    ShadowOutcome,
    compare_outcomes,
    extract_je_signature,
    persist_shadow_comparison,
)
from clearledger_core.telemetry import get_metrics
from clearledger_worker.graph import GraphRuntimeDeps, Tier2ExceptionState

logger = logging.getLogger("clearledger.worker.shadow")
tracer = trace.get_tracer("clearledger.worker.shadow")


def _outcome_from_state(
    *,
    version: str,
    proposal: dict[str, Any],
    verdict: dict[str, Any],
    llm_usage: dict[str, Any],
    latency_ms: int,
) -> ShadowOutcome:
    return ShadowOutcome(
        version=version,
        effective_action=str(verdict.get("effective_action", "ESCALATE_FRAUD_OR_POLICY")),
        variance_amount=Decimal(str(proposal.get("variance_amount", "0.0000"))),
        has_fraud_flag=bool(verdict.get("has_fraud_flag", False)),
        can_auto_post=bool(verdict.get("can_auto_post", False)),
        je_lines=extract_je_signature(proposal),
        cost_usd=Decimal(str(llm_usage.get("estimated_cost_usd", "0.000000"))),
        latency_ms=max(0, latency_ms),
    )


class ShadowRunner:
    """Runs read-only Challenger evaluations with strict fault isolation from the live path."""

    def __init__(
        self,
        *,
        champion_graph: Any,
        deps: GraphRuntimeDeps,
        challenger_graph: Any | None = None,
        challenger_version: str | None = None,
        aws_settings: AwsSettings | None = None,
    ) -> None:
        self._champion_graph = champion_graph
        self._challenger_graph = challenger_graph or champion_graph
        self._deps = deps
        self._challenger_version = challenger_version or f"{deps.graph_version}-challenger"
        self._aws_settings = aws_settings or AwsSettings()
        self._sqs_client: Any | None = None
        self._shadow_queue_url: str | None = None

    def _get_sqs_and_shadow_url(self) -> tuple[Any, str]:
        if self._sqs_client is None:
            self._sqs_client = _build_boto_client("sqs", self._aws_settings)
        if self._shadow_queue_url is None:
            self._shadow_queue_url = str(
                self._sqs_client.get_queue_url(
                    QueueName=self._aws_settings.clearledger_shadow_queue
                )["QueueUrl"]
            )
        return self._sqs_client, self._shadow_queue_url

    async def evaluate_exception(self, exception_id: UUID) -> dict[str, Any]:
        """Run read-only shadow comparison; Challenger faults are isolated and never crash."""
        with self._deps.session_factory() as session:
            exc = session.get(ReconciliationException, exception_id)
            if exc is None:
                return {
                    "exception_id": str(exception_id),
                    "evaluated": False,
                    "isolated_error": f"ReconciliationException not found: {exception_id}",
                }
            base_state: Tier2ExceptionState = {
                "exception_id": str(exc.exception_id),
                "entity_code": exc.entity_code,
                "invoice_id": str(exc.invoice_id) if exc.invoice_id else None,
                "bank_tx_id": str(exc.bank_tx_id) if exc.bank_tx_id else None,
                "exception_type": exc.exception_type,
                "variance_amount": f"{exc.variance_amount:.4f}",
                "currency_code": exc.currency_code,
                "rollout_mode": "shadow",
            }
            existing_res = dict(exc.resolution_json or {})

        # 1. Build Champion outcome from persisted live resolution (or read-only baseline pass)
        if isinstance(existing_res.get("control_verdict"), dict) and isinstance(
            existing_res.get("proposal"), dict
        ):
            champion_outcome = _outcome_from_state(
                version=self._deps.graph_version,
                proposal=existing_res["proposal"],
                verdict=existing_res["control_verdict"],
                llm_usage=dict(existing_res.get("llm_usage") or {}),
                latency_ms=int(existing_res.get("champion_latency_ms", 0)),
            )
        else:
            champ_thread = f"shadow-champ-{exception_id}-{uuid4().hex[:8]}"
            champ_state: Tier2ExceptionState = {
                **base_state,
                "variant": "champion",
                "thread_id": champ_thread,
            }
            t0 = time.perf_counter()
            champ_res: dict[str, Any] = await self._champion_graph.ainvoke(
                champ_state,
                config={"configurable": {"thread_id": champ_thread}},
            )
            champ_ms = int((time.perf_counter() - t0) * 1000)
            champion_outcome = _outcome_from_state(
                version=self._deps.graph_version,
                proposal=dict(champ_res.get("proposal") or {}),
                verdict=dict(champ_res.get("control_verdict") or {}),
                llm_usage=dict(champ_res.get("llm_usage") or {}),
                latency_ms=champ_ms,
            )

        # 2. Run Challenger strictly isolated (read-only, zero ERP writes, never disrupts live)
        try:
            chall_thread = f"shadow-chall-{exception_id}-{uuid4().hex[:8]}"
            chall_state: Tier2ExceptionState = {
                **base_state,
                "variant": "challenger",
                "thread_id": chall_thread,
            }
            t1 = time.perf_counter()
            chall_res: dict[str, Any] = await self._challenger_graph.ainvoke(
                chall_state,
                config={"configurable": {"thread_id": chall_thread}},
            )
            chall_ms = int((time.perf_counter() - t1) * 1000)
            challenger_outcome = _outcome_from_state(
                version=self._challenger_version,
                proposal=dict(chall_res.get("proposal") or {}),
                verdict=dict(chall_res.get("control_verdict") or {}),
                llm_usage=dict(chall_res.get("llm_usage") or {}),
                latency_ms=chall_ms,
            )
        except Exception as exc_err:
            logger.warning(
                "Isolated Challenger shadow failure for exception %s: %s",
                exception_id,
                exc_err,
            )
            return {
                "exception_id": str(exception_id),
                "evaluated": False,
                "isolated_error": str(exc_err),
            }

        with tracer.start_as_current_span(
            "worker.shadow_compare",
            attributes={"clearledger.exception_id": str(exception_id)},
        ):
            metrics = compare_outcomes(
                exception_id=exception_id,
                champion=champion_outcome,
                challenger=challenger_outcome,
            )
        with self._deps.session_factory() as session:
            row = persist_shadow_comparison(session, metrics)
            comp_id = str(row.comparison_id)

        get_metrics().record_shadow_comparison(
            decision_match=metrics.decision_match,
            gl_exact_match=metrics.gl_exact_match,
            dollar_leakage_usd=float(metrics.dollar_leakage),
        )

        return {
            "comparison_id": comp_id,
            "exception_id": str(exception_id),
            "evaluated": True,
            "decision_match": metrics.decision_match,
            "gl_exact_match": metrics.gl_exact_match,
            "dollar_leakage": f"{metrics.dollar_leakage:.4f}",
            "champion_decision": metrics.champion_decision,
            "challenger_decision": metrics.challenger_decision,
            "isolated_error": None,
        }

    def _receive_shadow_batch(
        self, *, max_messages: int, wait_seconds: int
    ) -> list[dict[str, Any]]:
        sqs, url = self._get_sqs_and_shadow_url()
        resp: dict[str, Any] = sqs.receive_message(
            QueueUrl=url,
            MaxNumberOfMessages=max_messages,
            WaitTimeSeconds=wait_seconds,
            MessageAttributeNames=["All"],
        )
        return list(resp.get("Messages", []))

    def _delete_shadow_message(self, receipt_handle: str) -> None:
        sqs, url = self._get_sqs_and_shadow_url()
        sqs.delete_message(QueueUrl=url, ReceiptHandle=receipt_handle)

    def _report_shadow_queue_depths(self) -> None:
        try:
            sqs, url = self._get_sqs_and_shadow_url()
            attrs = sqs.get_queue_attributes(
                QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"]
            ).get("Attributes", {})
            get_metrics().record_sqs_queue_depth(
                queue_name=self._aws_settings.clearledger_shadow_queue,
                approximate_messages=int(attrs.get("ApproximateNumberOfMessages", 0)),
            )
            dlq_name = f"{self._aws_settings.clearledger_shadow_queue}-dlq"
            dlq_url = str(sqs.get_queue_url(QueueName=dlq_name)["QueueUrl"])
            dlq_attrs = sqs.get_queue_attributes(
                QueueUrl=dlq_url, AttributeNames=["ApproximateNumberOfMessages"]
            ).get("Attributes", {})
            get_metrics().record_sqs_queue_depth(
                queue_name=dlq_name,
                approximate_messages=int(dlq_attrs.get("ApproximateNumberOfMessages", 0)),
            )
        except Exception:
            logger.debug("Skipping shadow SQS queue depth metric collection", exc_info=True)

    async def poll_shadow_sqs_once(self, *, max_messages: int = 5, wait_seconds: int = 1) -> int:
        """Consume one shadow-fanout batch; isolated Challenger errors never block the queue."""
        await asyncio.to_thread(self._report_shadow_queue_depths)
        messages = await asyncio.to_thread(
            self._receive_shadow_batch,
            max_messages=max_messages,
            wait_seconds=wait_seconds,
        )
        evaluated = 0
        for msg in messages:
            try:
                body = json.loads(msg["Body"])
                exc_id = UUID(str(body["exception_id"]))
                res = await self.evaluate_exception(exc_id)
                if res.get("evaluated"):
                    evaluated += 1
            except Exception:
                logger.exception("Isolated shadow SQS message error")
            finally:
                # Always delete shadow messages so Challenger faults never back up live ops
                await asyncio.to_thread(self._delete_shadow_message, str(msg["ReceiptHandle"]))
        return evaluated
