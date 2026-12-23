"""Copy observability configs into the shared ECS task volume, rewriting hostnames to 127.0.0.1."""

from __future__ import annotations

import shutil
from pathlib import Path

SRC = Path("/opt/clearledger-observability")
DST = Path("/shared-config")

ECS_HOST_REWRITES: dict[str, str] = {
    "tempo:4317": "127.0.0.1:4327",
    "http://loki:3100": "http://127.0.0.1:3100",
    "http://prometheus:9090": "http://127.0.0.1:9090",
    "http://tempo:3200": "http://127.0.0.1:3200",
    "alertmanager:9093": "127.0.0.1:9093",
    "otel-collector:8889": "127.0.0.1:8889",
    "/etc/prometheus/alerts.yml": "/shared-config/alerts.yml",
    "/var/lib/grafana/dashboards": "/shared-config/grafana/dashboards",
}

# Avoid 4317/4318 loopback port collision between otel-collector and tempo in ECS awsvpc tasks
TEMPO_PORT_REWRITES: dict[str, str] = {
    "0.0.0.0:4317": "127.0.0.1:4327",
    "0.0.0.0:4318": "127.0.0.1:4328",
}


def main() -> None:
    if DST.exists():
        for child in DST.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    DST.mkdir(parents=True, exist_ok=True)

    for src_path in SRC.rglob("*"):
        rel = src_path.relative_to(SRC)
        if rel.name in {"Dockerfile", "prepare-ecs-config.py"}:
            continue
        dst_path = DST / rel
        if src_path.is_dir():
            dst_path.mkdir(parents=True, exist_ok=True)
            continue
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if src_path.suffix in {".yaml", ".yml", ".json"}:
            text = src_path.read_text(encoding="utf-8")
            for old, new in ECS_HOST_REWRITES.items():
                text = text.replace(old, new)
            if rel.name == "tempo-config.yaml":
                for old, new in TEMPO_PORT_REWRITES.items():
                    text = text.replace(old, new)
            dst_path.write_text(text, encoding="utf-8")
        else:
            shutil.copy2(src_path, dst_path)


if __name__ == "__main__":
    main()
