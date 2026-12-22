"""SQS exception and shadow-fanout publisher (Moto locally, AWS SQS in cloud)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel

from clearledger_core.aws import AwsSettings, _build_boto_client


class SqsExceptionMessage(BaseModel):
    """Structured exception event published to SQS for Tier-2 and Shadow processing."""

    exception_id: UUID
    run_id: UUID | None = None
    entity_code: str
    invoice_id: UUID | None = None
    bank_tx_id: UUID | None = None
    exception_type: str
    variance_amount: str
    currency_code: str
    rollout_mode: str = "hitl_copilot"
    variant: str = "champion"


class SqsPublisher:
    """Lazy-initialized SQS publisher supporting live exceptions and shadow fan-out."""

    def __init__(self, settings: AwsSettings | None = None) -> None:
        self._settings = settings or AwsSettings()
        self._client: Any | None = None
        self._queue_urls: dict[str, str] = {}

    def _sqs(self) -> Any:
        if self._client is None:
            self._client = _build_boto_client("sqs", self._settings)
        return self._client

    def _get_queue_url(self, queue_name: str) -> str:
        cached = self._queue_urls.get(queue_name)
        if cached is not None:
            return cached
        url: str = self._sqs().get_queue_url(QueueName=queue_name)["QueueUrl"]
        self._queue_urls[queue_name] = url
        return url

    def publish_exception(
        self,
        message: SqsExceptionMessage,
        *,
        shadow_enabled: bool = False,
    ) -> tuple[str, str | None]:
        """Send exception message to live queue and optionally mirror to shadow-fanout."""
        sqs = self._sqs()
        live_url = self._get_queue_url(self._settings.clearledger_exceptions_queue)
        live_resp = sqs.send_message(
            QueueUrl=live_url,
            MessageBody=message.model_dump_json(),
            MessageAttributes={
                "entity_code": {"DataType": "String", "StringValue": message.entity_code},
                "exception_type": {"DataType": "String", "StringValue": message.exception_type},
                "variant": {"DataType": "String", "StringValue": "champion"},
            },
        )
        live_msg_id = str(live_resp["MessageId"])

        shadow_msg_id: str | None = None
        if shadow_enabled:
            shadow_url = self._get_queue_url(self._settings.clearledger_shadow_queue)
            shadow_payload = message.model_copy(update={"variant": "challenger"})
            shadow_resp = sqs.send_message(
                QueueUrl=shadow_url,
                MessageBody=shadow_payload.model_dump_json(),
                MessageAttributes={
                    "entity_code": {"DataType": "String", "StringValue": message.entity_code},
                    "exception_type": {
                        "DataType": "String",
                        "StringValue": message.exception_type,
                    },
                    "variant": {"DataType": "String", "StringValue": "challenger"},
                },
            )
            shadow_msg_id = str(shadow_resp["MessageId"])

        return live_msg_id, shadow_msg_id
