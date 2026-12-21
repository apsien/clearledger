"""AWS / Moto S3 artifact store and SQS queue bootstrap helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import boto3
import botocore.session
from botocore.exceptions import ClientError
from pydantic_settings import BaseSettings, SettingsConfigDict


class AwsSettings(BaseSettings):
    """AWS / Moto connection and resource settings."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    aws_region: str = "us-east-2"
    aws_endpoint_url: str | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    clearledger_artifacts_bucket: str = "clearledger-local-artifacts"
    clearledger_exceptions_queue: str = "clearledger-reconciliation-exceptions"
    clearledger_shadow_queue: str = "clearledger-shadow-fanout"


@dataclass(frozen=True)
class AwsBootstrapSummary:
    """Identifiers created or verified by ensure_aws_resources()."""

    bucket: str
    exceptions_queue_url: str
    exceptions_dlq_url: str
    shadow_queue_url: str
    shadow_dlq_url: str


def _build_boto_client(service_name: str, settings: AwsSettings) -> Any:
    """Create a boto3 client, ignoring ambient AWS_PROFILE when explicit creds are set."""
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        bc_session = botocore.session.Session(
            session_vars={"profile": (None, None, None, None)},
        )
        session = boto3.Session(
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
            region_name=settings.aws_region,
            botocore_session=bc_session,
        )
    else:
        session = boto3.Session(region_name=settings.aws_region)

    kwargs: dict[str, Any] = {}
    if settings.aws_endpoint_url:
        kwargs["endpoint_url"] = settings.aws_endpoint_url
    return session.client(service_name, **kwargs)


class ArtifactStore:
    """Typed S3 wrapper for invoice PDFs, remittance emails, policies, and SOX bundles."""

    def __init__(self, settings: AwsSettings | None = None) -> None:
        self._settings = settings or AwsSettings()
        self._client: Any | None = None
        self.bucket = self._settings.clearledger_artifacts_bucket

    def _s3(self) -> Any:
        if self._client is None:
            self._client = _build_boto_client("s3", self._settings)
        return self._client

    def ensure_bucket(self) -> str:
        """Create the artifacts bucket if it does not already exist."""
        client = self._s3()
        try:
            client.head_bucket(Bucket=self.bucket)
        except ClientError:
            if self._settings.aws_region == "us-east-1":
                client.create_bucket(Bucket=self.bucket)
            else:
                client.create_bucket(
                    Bucket=self.bucket,
                    CreateBucketConfiguration={"LocationConstraint": self._settings.aws_region},
                )
        return self.bucket

    def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Upload binary content to S3 and return the object key."""
        self._s3().put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    def put_text(
        self,
        key: str,
        text_body: str,
        *,
        content_type: str = "text/plain; charset=utf-8",
    ) -> str:
        """Upload UTF-8 text content to S3 and return the object key."""
        return self.put_bytes(key, text_body.encode("utf-8"), content_type=content_type)

    def get_bytes(self, key: str) -> bytes:
        """Download raw object bytes from S3."""
        response = self._s3().get_object(Bucket=self.bucket, Key=key)
        body: bytes = response["Body"].read()
        return body

    def list_keys(self, prefix: str = "") -> list[str]:
        """List object keys under the given prefix."""
        keys: list[str] = []
        paginator = self._s3().get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                keys.append(str(item["Key"]))
        return sorted(keys)


def _ensure_queue_with_dlq(
    sqs: Any, queue_name: str, max_receive_count: int = 3
) -> tuple[str, str]:
    dlq_name = f"{queue_name}-dlq"
    dlq_url: str = sqs.create_queue(QueueName=dlq_name)["QueueUrl"]
    dlq_arn: str = sqs.get_queue_attributes(
        QueueUrl=dlq_url,
        AttributeNames=["QueueArn"],
    )["Attributes"]["QueueArn"]

    redrive_policy = json.dumps(
        {
            "deadLetterTargetArn": dlq_arn,
            "maxReceiveCount": str(max_receive_count),
        }
    )
    queue_url: str = sqs.create_queue(
        QueueName=queue_name,
        Attributes={"RedrivePolicy": redrive_policy},
    )["QueueUrl"]
    return queue_url, dlq_url


def ensure_aws_resources(settings: AwsSettings | None = None) -> AwsBootstrapSummary:
    """Idempotently create ClearLedger S3 bucket and SQS queues with DLQs."""
    cfg = settings or AwsSettings()
    store = ArtifactStore(cfg)
    bucket = store.ensure_bucket()

    sqs = _build_boto_client("sqs", cfg)
    exc_url, exc_dlq_url = _ensure_queue_with_dlq(sqs, cfg.clearledger_exceptions_queue)
    shadow_url, shadow_dlq_url = _ensure_queue_with_dlq(sqs, cfg.clearledger_shadow_queue)

    return AwsBootstrapSummary(
        bucket=bucket,
        exceptions_queue_url=exc_url,
        exceptions_dlq_url=exc_dlq_url,
        shadow_queue_url=shadow_url,
        shadow_dlq_url=shadow_dlq_url,
    )


def main() -> None:
    summary = ensure_aws_resources()
    print(
        json.dumps(
            {
                "bucket": summary.bucket,
                "exceptions_queue_url": summary.exceptions_queue_url,
                "exceptions_dlq_url": summary.exceptions_dlq_url,
                "shadow_queue_url": summary.shadow_queue_url,
                "shadow_dlq_url": summary.shadow_dlq_url,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
