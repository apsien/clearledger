FROM python:3.12.16-slim

WORKDIR /opt/clearledger-observability
COPY infra/observability/ /opt/clearledger-observability/

ENTRYPOINT ["python", "/opt/clearledger-observability/prepare-ecs-config.py"]
