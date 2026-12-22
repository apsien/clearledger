"""Unit tests for OpenTelemetry instrumentation, domain metrics, and observability configs."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from clearledger_core.telemetry import (
    JsonTraceFormatter,
    TelemetrySettings,
    configure_telemetry,
    get_metrics,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
OBS_DIR = REPO_ROOT / "infra" / "observability"


def test_telemetry_stays_disabled_when_otlp_endpoint_unset() -> None:
    cfg = TelemetrySettings(otel_enabled=True, otel_exporter_otlp_endpoint="", otel_log_json=False)
    out = configure_telemetry("noop-check", settings=cfg)
    assert out["enabled"] is False
    assert out["tracer_provider"] is None
    assert out["meter_provider"] is None


def test_telemetry_exports_spans_metrics_and_trace_correlated_logs() -> None:
    span_exporter = InMemorySpanExporter()
    metric_reader = InMemoryMetricReader()
    log_exporter = InMemoryLogRecordExporter()

    app = FastAPI()

    @app.get("/ping")
    def ping() -> dict[str, str]:
        logging.getLogger("clearledger.test").info("ping handled")
        return {"pong": "ok"}

    cfg = TelemetrySettings(
        clearledger_env="test",
        clearledger_git_sha="abc1234",
        otel_enabled=True,
        otel_exporter_otlp_endpoint="",
        otel_log_json=True,
    )
    out = configure_telemetry(
        "test-svc",
        app=app,
        settings=cfg,
        span_processor=SimpleSpanProcessor(span_exporter),
        metric_reader=metric_reader,
        log_processor=SimpleLogRecordProcessor(log_exporter),
    )
    assert out["enabled"] is True

    # Exercise FastAPI request instrumentation + log bridging
    with TestClient(app) as client:
        resp = client.get("/ping")
        assert resp.status_code == 200

    # Exercise JsonTraceFormatter inside an active span
    tracer = trace.get_tracer("clearledger.test")
    formatter = JsonTraceFormatter(service_name="clearledger-test-svc", environment="test")
    with tracer.start_as_current_span("clearledger.test_span"):
        rec = logging.LogRecord(
            name="clearledger.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello %s",
            args=("trace",),
            exc_info=None,
        )
        formatted = json.loads(formatter.format(rec))
        assert formatted["message"] == "hello trace"
        assert formatted["service"] == "clearledger-test-svc"
        assert formatted["trace_id"] is not None and len(formatted["trace_id"]) == 32
        assert formatted["span_id"] is not None and len(formatted["span_id"]) == 16

    # Exercise all ClearLedger domain metrics
    m = get_metrics()
    m.record_reconciliation_run(entity_code="US-HQ", reconciled_count=75, exceptions_count=29)
    m.record_exception_processed(
        entity_code="US-HQ",
        exception_type="price_variance",
        action="PROPOSE_AJE",
        rollout_mode="hitl_copilot",
        paused_for_hitl=True,
    )
    m.record_exception_decision(decision="approve", approver_role="controller")
    m.record_gateway_call(
        endpoint="chat",
        provider="bedrock",
        model="us.anthropic.claude-sonnet-4-6",
        tier="reasoning",
        variant="champion",
        failover_used=True,
        status="ok",
        latency_ms=420.5,
        cost_usd=0.0025,
    )
    m.record_shadow_comparison(
        decision_match=True,
        gl_exact_match=True,
        dollar_leakage_usd=0.0,
    )
    m.record_sqs_queue_depth(
        queue_name="clearledger-reconciliation-exceptions-dlq", approximate_messages=0
    )

    # Verify spans
    span_names = {s.name for s in span_exporter.get_finished_spans()}
    assert "clearledger.test_span" in span_names
    assert any("ping" in name for name in span_names)

    # Verify domain metrics exported
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None
    exported_names: set[str] = set()
    for rm in metrics_data.resource_metrics:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                exported_names.add(metric.name)

    expected_metrics = {
        "clearledger.reconciliation.runs",
        "clearledger.reconciliation.invoices",
        "clearledger.exceptions.processed",
        "clearledger.exceptions.decisions",
        "clearledger.gateway.requests",
        "clearledger.gateway.cost_usd",
        "clearledger.gateway.latency_ms",
        "clearledger.shadow.comparisons",
        "clearledger.sqs.queue_depth",
    }
    assert expected_metrics.issubset(exported_names)

    # Verify bridged logs reached the OpenTelemetry log exporter
    exported_logs = log_exporter.get_finished_logs()
    assert any("ping handled" in str(entry.log_record.body) for entry in exported_logs)


def test_observability_yaml_configs_and_grafana_dashboards_are_valid() -> None:
    otel_cfg = yaml.safe_load((OBS_DIR / "otel-collector.yaml").read_text())
    assert set(otel_cfg["service"]["pipelines"].keys()) == {"traces", "metrics", "logs"}

    prom_cfg = yaml.safe_load((OBS_DIR / "prometheus.yml").read_text())
    scrape_jobs = {j["job_name"] for j in prom_cfg["scrape_configs"]}
    assert "clearledger-otel-collector" in scrape_jobs

    alerts_cfg = yaml.safe_load((OBS_DIR / "alerts.yml").read_text())
    alert_names = {rule["alert"] for group in alerts_cfg["groups"] for rule in group["rules"]}
    assert {
        "ClearLedgerDollarLeakageDetected",
        "ClearLedgerSqsDlqNonEmpty",
        "ClearLedgerLlmFailoverActive",
    }.issubset(alert_names)

    am_cfg = yaml.safe_load((OBS_DIR / "alertmanager.yml").read_text())
    assert am_cfg["route"]["receiver"] == "clearledger-default"

    loki_cfg = yaml.safe_load((OBS_DIR / "loki-config.yaml").read_text())
    assert loki_cfg["limits_config"]["allow_structured_metadata"] is True

    tempo_cfg = yaml.safe_load((OBS_DIR / "tempo-config.yaml").read_text())
    assert "otlp" in tempo_cfg["distributor"]["receivers"]

    ds_cfg = yaml.safe_load(
        (OBS_DIR / "grafana/provisioning/datasources/datasources.yaml").read_text()
    )
    ds_uids = {d["uid"] for d in ds_cfg["datasources"]}
    assert ds_uids == {"prometheus", "loki", "tempo"}

    dashboards_dir = OBS_DIR / "grafana" / "dashboards"
    dashboard_files = sorted(dashboards_dir.glob("*.json"))
    assert len(dashboard_files) == 3
    for dash_path in dashboard_files:
        dash = json.loads(dash_path.read_text())
        assert dash["uid"].startswith("clearledger-")
        assert len(dash["panels"]) >= 5
