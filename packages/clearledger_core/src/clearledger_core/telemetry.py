"""OpenTelemetry tracing, metrics, and JSON-structured logging for ClearLedger services.

When ``OTEL_EXPORTER_OTLP_ENDPOINT`` is unset (e.g., local unit tests and CI), OTLP network
exporters stay disabled so services incur zero external calls or connection warnings. When
configured (local ``--profile observability`` or AWS ECS ``observability`` sidecar), traces,
metrics, and structured logs flow over OTLP/HTTP to the OpenTelemetry Collector -> Tempo,
Prometheus, and Loki.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider, LogRecordProcessor
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic_settings import BaseSettings, SettingsConfigDict

from clearledger_core import __version__

_SEVERITY_MAP: dict[int, SeverityNumber] = {
    logging.DEBUG: SeverityNumber.DEBUG,
    logging.INFO: SeverityNumber.INFO,
    logging.WARNING: SeverityNumber.WARN,
    logging.ERROR: SeverityNumber.ERROR,
    logging.CRITICAL: SeverityNumber.FATAL,
}

_HTTPX_INSTRUMENTED = False
_CONFIGURED_SERVICES: set[str] = set()
_ACTIVE_PROVIDERS: list[Any] = []


class TelemetrySettings(BaseSettings):
    """OpenTelemetry and structured logging configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    clearledger_env: str = "local"
    clearledger_git_sha: str = "dev"
    clearledger_log_level: str = "INFO"
    otel_enabled: bool = True
    otel_exporter_otlp_endpoint: str = ""
    otel_metric_export_interval_ms: int = 15000
    otel_log_json: bool = True


class JsonTraceFormatter(logging.Formatter):
    """Single-line JSON log formatter enriched with active OpenTelemetry trace/span IDs."""

    def __init__(self, *, service_name: str, environment: str) -> None:
        super().__init__()
        self._service_name = service_name
        self._environment = environment

    def format(self, record: logging.LogRecord) -> str:
        span_ctx = trace.get_current_span().get_span_context()
        trace_id = f"{span_ctx.trace_id:032x}" if span_ctx and span_ctx.is_valid else None
        span_id = f"{span_ctx.span_id:016x}" if span_ctx and span_ctx.is_valid else None

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "service": self._service_name,
            "environment": self._environment,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class OtelLogBridgeHandler(logging.Handler):
    """Bridges standard Python logging records into an OpenTelemetry LoggerProvider."""

    def __init__(self, logger_provider: LoggerProvider, *, level: int = logging.INFO) -> None:
        super().__init__(level=level)
        self._logger_provider = logger_provider

    def emit(self, record: logging.LogRecord) -> None:
        # Avoid feedback loops from OTLP exporter / urllib3 / httpx transport loggers
        if record.name.startswith(("opentelemetry", "urllib3", "httpx", "httpcore")):
            return
        otel_logger = self._logger_provider.get_logger(record.name)
        severity = _SEVERITY_MAP.get(record.levelno, SeverityNumber.INFO)
        exc_obj = (
            record.exc_info[1]
            if record.exc_info and isinstance(record.exc_info[1], BaseException)
            else None
        )
        otel_logger.emit(
            timestamp=int(record.created * 1_000_000_000),
            severity_number=severity,
            severity_text=record.levelname,
            body=record.getMessage(),
            attributes={
                "code.filepath": record.pathname,
                "code.lineno": record.lineno,
                "logger.name": record.name,
            },
            exception=exc_obj,
        )


def _configure_logging(
    service_name: str,
    cfg: TelemetrySettings,
    logger_provider: LoggerProvider | None,
) -> None:
    root = logging.getLogger()
    level = getattr(logging, cfg.clearledger_log_level.upper(), logging.INFO)
    root.setLevel(level)

    if cfg.otel_log_json and not any(
        isinstance(getattr(h, "formatter", None), JsonTraceFormatter) for h in root.handlers
    ):
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(level)
        stream_handler.setFormatter(
            JsonTraceFormatter(service_name=service_name, environment=cfg.clearledger_env)
        )
        root.addHandler(stream_handler)

    if logger_provider is not None and not any(
        isinstance(h, OtelLogBridgeHandler) for h in root.handlers
    ):
        root.addHandler(OtelLogBridgeHandler(logger_provider, level=level))


def configure_telemetry(
    service_name: str,
    *,
    app: FastAPI | None = None,
    settings: TelemetrySettings | None = None,
    span_processor: SpanProcessor | None = None,
    metric_reader: MetricReader | None = None,
    log_processor: LogRecordProcessor | None = None,
) -> dict[str, Any]:
    """Initialize OpenTelemetry tracing, metrics, and logging for a ClearLedger service.

    Returns created provider references (useful for tests and graceful shutdown).
    """
    global _HTTPX_INSTRUMENTED

    cfg = settings or TelemetrySettings()
    full_service_name = (
        service_name if service_name.startswith("clearledger-") else f"clearledger-{service_name}"
    )
    endpoint = cfg.otel_exporter_otlp_endpoint.rstrip("/")
    custom_test_wiring = any(x is not None for x in (span_processor, metric_reader, log_processor))
    should_export = cfg.otel_enabled and (bool(endpoint) or custom_test_wiring)

    resource = Resource.create(
        {
            "service.name": full_service_name,
            "service.version": __version__,
            "deployment.environment.name": cfg.clearledger_env,
            "service.git.sha": cfg.clearledger_git_sha,
        }
    )

    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None
    logger_provider: LoggerProvider | None = None

    if should_export and (custom_test_wiring or full_service_name not in _CONFIGURED_SERVICES):
        tracer_provider = TracerProvider(resource=resource)
        if span_processor is not None:
            tracer_provider.add_span_processor(span_processor)
        elif endpoint:
            tracer_provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces"))
            )
        trace.set_tracer_provider(tracer_provider)

        readers: list[MetricReader] = []
        if metric_reader is not None:
            readers.append(metric_reader)
        elif endpoint:
            readers.append(
                PeriodicExportingMetricReader(
                    OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics"),
                    export_interval_millis=cfg.otel_metric_export_interval_ms,
                )
            )
        meter_provider = MeterProvider(resource=resource, metric_readers=readers)
        metrics.set_meter_provider(meter_provider)

        logger_provider = LoggerProvider(resource=resource)
        if log_processor is not None:
            logger_provider.add_log_record_processor(log_processor)
        elif endpoint:
            logger_provider.add_log_record_processor(
                BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{endpoint}/v1/logs"))
            )

        _ACTIVE_PROVIDERS.extend([tracer_provider, meter_provider, logger_provider])
        _CONFIGURED_SERVICES.add(full_service_name)

        if not _HTTPX_INSTRUMENTED:
            HTTPXClientInstrumentor().instrument()  # type: ignore[no-untyped-call]
            _HTTPX_INSTRUMENTED = True

    if should_export or cfg.otel_log_json:
        _configure_logging(full_service_name, cfg, logger_provider)

    if app is not None and should_export and not getattr(app.state, "_otel_instrumented", False):
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=tracer_provider or trace.get_tracer_provider(),
            meter_provider=meter_provider or metrics.get_meter_provider(),
            excluded_urls="/healthz",
        )
        app.state._otel_instrumented = True

    return {
        "service_name": full_service_name,
        "enabled": should_export,
        "tracer_provider": tracer_provider,
        "meter_provider": meter_provider,
        "logger_provider": logger_provider,
    }


def shutdown_telemetry() -> None:
    """Flush and shut down active OpenTelemetry providers cleanly."""
    for provider in list(_ACTIVE_PROVIDERS):
        shutdown_fn = getattr(provider, "shutdown", None)
        if callable(shutdown_fn):
            shutdown_fn()
    _ACTIVE_PROVIDERS.clear()


class ClearLedgerMetrics:
    """Typed OpenTelemetry domain metrics shared across ClearLedger services."""

    def _meter(self) -> metrics.Meter:
        return metrics.get_meter("clearledger", version=__version__)

    def record_reconciliation_run(
        self,
        *,
        entity_code: str,
        reconciled_count: int,
        exceptions_count: int,
    ) -> None:
        m = self._meter()
        m.create_counter(
            "clearledger.reconciliation.runs",
            description="Number of reconciliation batches executed",
        ).add(1, {"entity_code": entity_code})
        inv_counter = m.create_counter(
            "clearledger.reconciliation.invoices",
            description="Invoices evaluated during reconciliation runs",
        )
        if reconciled_count > 0:
            inv_counter.add(reconciled_count, {"entity_code": entity_code, "outcome": "reconciled"})
        if exceptions_count > 0:
            inv_counter.add(exceptions_count, {"entity_code": entity_code, "outcome": "exception"})

    def record_exception_processed(
        self,
        *,
        entity_code: str,
        exception_type: str,
        action: str,
        rollout_mode: str,
        paused_for_hitl: bool,
    ) -> None:
        self._meter().create_counter(
            "clearledger.exceptions.processed",
            description="Reconciliation exceptions processed by the workflow engine",
        ).add(
            1,
            {
                "entity_code": entity_code,
                "exception_type": exception_type,
                "action": action,
                "rollout_mode": rollout_mode,
                "paused_for_hitl": str(paused_for_hitl).lower(),
            },
        )

    def record_exception_decision(
        self,
        *,
        decision: str,
        approver_role: str,
    ) -> None:
        self._meter().create_counter(
            "clearledger.exceptions.decisions",
            description="Human reviewer decisions recorded on exceptions",
        ).add(1, {"decision": decision, "approver_role": approver_role})

    def record_gateway_call(
        self,
        *,
        endpoint: str,
        provider: str,
        model: str,
        tier: str,
        variant: str,
        failover_used: bool,
        status: str,
        latency_ms: float,
        cost_usd: float,
    ) -> None:
        m = self._meter()
        m.create_counter(
            "clearledger.gateway.requests",
            description="Total LLM and RAG gateway calls",
        ).add(
            1,
            {
                "endpoint": endpoint,
                "provider": provider,
                "model": model,
                "failover": str(failover_used).lower(),
                "status": status,
            },
        )
        if cost_usd > 0.0:
            m.create_counter(
                "clearledger.gateway.cost_usd",
                description="Estimated USD spend recorded by the LLM gateway",
            ).add(
                cost_usd,
                {
                    "endpoint": endpoint,
                    "provider": provider,
                    "model": model,
                    "variant": variant,
                },
            )
        m.create_histogram(
            "clearledger.gateway.latency_ms",
            description="LLM and RAG gateway request duration in milliseconds",
        ).record(latency_ms, {"endpoint": endpoint, "provider": provider, "tier": tier})

    def record_shadow_comparison(
        self,
        *,
        decision_match: bool,
        gl_exact_match: bool,
        dollar_leakage_usd: float,
    ) -> None:
        m = self._meter()
        m.create_counter(
            "clearledger.shadow.comparisons",
            description="Parallel rollout comparisons evaluated",
        ).add(
            1,
            {
                "decision_match": str(decision_match).lower(),
                "gl_exact_match": str(gl_exact_match).lower(),
            },
        )
        if dollar_leakage_usd > 0.0:
            m.create_counter(
                "clearledger.shadow.dollar_leakage_usd",
                description="Dollar leakage detected during parallel evaluation (must be 0)",
            ).add(dollar_leakage_usd)

    def record_sqs_queue_depth(self, *, queue_name: str, approximate_messages: int) -> None:
        self._meter().create_gauge(
            "clearledger.sqs.queue_depth",
            description="Approximate number of visible messages in SQS queues and DLQs",
        ).set(approximate_messages, {"queue": queue_name})


_METRICS = ClearLedgerMetrics()


def get_metrics() -> ClearLedgerMetrics:
    """Return the shared ClearLedger domain metrics recorder."""
    return _METRICS
