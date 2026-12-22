"""Tier-2 LangGraph runner and SQS exception queue consumer."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Literal
from uuid import UUID

from langgraph.types import Command
from opentelemetry import trace

from clearledger_core.aws import AwsSettings, _build_boto_client
from clearledger_core.db import ReconciliationException
from clearledger_core.telemetry import get_metrics
from clearledger_worker.graph import GraphRuntimeDeps, Tier2ExceptionState

logger = logging.getLogger("clearledger.worker")
tracer = trace.get_tracer("clearledger.worker")


class WorkerRunner:
    """Executes and resumes durable LangGraph Tier-2 workflows for reconciliation exceptions."""

    def __init__(
        self,
        *,
        graph: Any,
        deps: GraphRuntimeDeps,
        aws_settings: AwsSettings | None = None,
    ) -> None:
        self._graph = graph
        self._deps = deps
        self._aws_settings = aws_settings or AwsSettings()
        self._sqs_client: Any | None = None
        self._queue_url: str | None = None

    def _get_sqs_and_url(self) -> tuple[Any, str]:
        if self._sqs_client is None:
            self._sqs_client = _build_boto_client("sqs", self._aws_settings)
        if self._queue_url is None:
            self._queue_url = str(
                self._sqs_client.get_queue_url(
                    QueueName=self._aws_settings.clearledger_exceptions_queue
                )["QueueUrl"]
            )
        return self._sqs_client, self._queue_url

    async def process_exception(
        self,
        exception_id: UUID,
        *,
        rollout_mode: str | None = None,
        variant: str = "champion",
    ) -> dict[str, Any]:
        """Run the Tier-2 LangGraph workflow for one exception until completion or HITL pause."""
        with self._deps.session_factory() as session:
            exc = session.get(ReconciliationException, exception_id)
            if exc is None:
                raise LookupError(f"ReconciliationException not found: {exception_id}")
            thread_id = exc.langgraph_thread_id or f"exc-{exception_id}"
            effective_rollout = rollout_mode or exc.rollout_mode
            initial_state: Tier2ExceptionState = {
                "exception_id": str(exc.exception_id),
                "entity_code": exc.entity_code,
                "invoice_id": str(exc.invoice_id) if exc.invoice_id else None,
                "bank_tx_id": str(exc.bank_tx_id) if exc.bank_tx_id else None,
                "exception_type": exc.exception_type,
                "variance_amount": f"{exc.variance_amount:.4f}",
                "currency_code": exc.currency_code,
                "rollout_mode": effective_rollout,
                "variant": variant,
                "thread_id": thread_id,
            }

        config = {"configurable": {"thread_id": thread_id}}
        with tracer.start_as_current_span(
            "worker.process_exception",
            attributes={
                "clearledger.exception_id": str(exception_id),
                "clearledger.entity_code": initial_state["entity_code"],
                "clearledger.exception_type": initial_state["exception_type"],
                "clearledger.rollout_mode": effective_rollout,
                "clearledger.variant": variant,
            },
        ):
            result: dict[str, Any] = await self._graph.ainvoke(initial_state, config=config)
        paused = "__interrupt__" in result and bool(result["__interrupt__"])

        with self._deps.session_factory() as session:
            refreshed = session.get(ReconciliationException, exception_id)
            db_status = refreshed.status if refreshed is not None else "unknown"

        effective_action = str(result.get("control_verdict", {}).get("effective_action") or "none")
        get_metrics().record_exception_processed(
            entity_code=initial_state["entity_code"],
            exception_type=initial_state["exception_type"],
            action=effective_action,
            rollout_mode=effective_rollout,
            paused_for_hitl=paused,
        )

        return {
            "exception_id": str(exception_id),
            "thread_id": thread_id,
            "paused_for_hitl": paused,
            "status": db_status,
            "effective_action": result.get("control_verdict", {}).get("effective_action"),
            "posted_je_id": result.get("posted_je_id"),
            "dispute_memo_id": result.get("dispute_memo_id"),
            "s3_bundle_key": result.get("s3_bundle_key"),
            "evidence_hash": result.get("evidence_hash"),
        }

    async def resume_exception(
        self,
        exception_id: UUID,
        *,
        decision: Literal["approve", "reject", "escalate"],
        approver: str,
        approver_role: str,
        notes: str = "",
    ) -> dict[str, Any]:
        """Resume a durably checkpointed HITL LangGraph thread with a verified human decision."""
        with self._deps.session_factory() as session:
            exc = session.get(ReconciliationException, exception_id)
            if exc is None:
                raise LookupError(f"ReconciliationException not found: {exception_id}")
            if not exc.langgraph_thread_id:
                raise ValueError(
                    f"Exception {exception_id} has no active LangGraph checkpoint thread."
                )
            thread_id = exc.langgraph_thread_id

        config = {"configurable": {"thread_id": thread_id}}
        resume_payload = {
            "decision": decision,
            "approver": approver,
            "approver_role": approver_role,
            "notes": notes,
        }
        result: dict[str, Any] = await self._graph.ainvoke(
            Command(resume=resume_payload),
            config=config,
        )
        return {
            "exception_id": str(exception_id),
            "thread_id": thread_id,
            "paused_for_hitl": False,
            "status": result.get("final_status", "resolved"),
            "effective_action": result.get("control_verdict", {}).get("effective_action"),
            "posted_je_id": result.get("posted_je_id"),
            "dispute_memo_id": result.get("dispute_memo_id"),
            "s3_bundle_key": result.get("s3_bundle_key"),
            "evidence_hash": result.get("evidence_hash"),
        }

    def _receive_sqs_batch(self, *, max_messages: int, wait_seconds: int) -> list[dict[str, Any]]:
        sqs, url = self._get_sqs_and_url()
        resp: dict[str, Any] = sqs.receive_message(
            QueueUrl=url,
            MaxNumberOfMessages=max_messages,
            WaitTimeSeconds=wait_seconds,
            MessageAttributeNames=["All"],
        )
        return list(resp.get("Messages", []))

    def _delete_sqs_message(self, receipt_handle: str) -> None:
        sqs, url = self._get_sqs_and_url()
        sqs.delete_message(QueueUrl=url, ReceiptHandle=receipt_handle)

    def _report_queue_depths(self) -> None:
        try:
            sqs, url = self._get_sqs_and_url()
            attrs = sqs.get_queue_attributes(
                QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages"]
            ).get("Attributes", {})
            get_metrics().record_sqs_queue_depth(
                queue_name=self._aws_settings.clearledger_exceptions_queue,
                approximate_messages=int(attrs.get("ApproximateNumberOfMessages", 0)),
            )
            dlq_name = f"{self._aws_settings.clearledger_exceptions_queue}-dlq"
            dlq_url = str(sqs.get_queue_url(QueueName=dlq_name)["QueueUrl"])
            dlq_attrs = sqs.get_queue_attributes(
                QueueUrl=dlq_url, AttributeNames=["ApproximateNumberOfMessages"]
            ).get("Attributes", {})
            get_metrics().record_sqs_queue_depth(
                queue_name=dlq_name,
                approximate_messages=int(dlq_attrs.get("ApproximateNumberOfMessages", 0)),
            )
        except Exception:
            logger.debug("Skipping SQS queue depth metric collection", exc_info=True)

    async def poll_sqs_once(self, *, max_messages: int = 5, wait_seconds: int = 1) -> int:
        """Poll one batch from the live exception queue and process each message."""
        await asyncio.to_thread(self._report_queue_depths)
        messages = await asyncio.to_thread(
            self._receive_sqs_batch,
            max_messages=max_messages,
            wait_seconds=wait_seconds,
        )
        processed = 0
        for msg in messages:
            try:
                body = json.loads(msg["Body"])
                exc_id = UUID(str(body["exception_id"]))
                rollout = str(body.get("rollout_mode", "hitl_copilot"))
                variant = str(body.get("variant", "champion"))
                await self.process_exception(exc_id, rollout_mode=rollout, variant=variant)
                await asyncio.to_thread(self._delete_sqs_message, str(msg["ReceiptHandle"]))
                processed += 1
            except Exception:
                logger.exception("Failed processing SQS exception message; leaving for DLQ redrive")
        return processed
