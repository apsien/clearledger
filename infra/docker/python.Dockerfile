FROM python:3.12.16-slim

ARG SERVICE_DIR
ARG SERVICE_PORT=8000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

RUN pip install --no-cache-dir uv==0.13.7

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY packages/clearledger_core/src /app/packages/clearledger_core/src
COPY services/${SERVICE_DIR}/src /app/services/${SERVICE_DIR}/src

ENV PYTHONPATH="/app/packages/clearledger_core/src:/app/services/${SERVICE_DIR}/src"

RUN addgroup --system app && adduser --system --ingroup app app
USER app

EXPOSE ${SERVICE_PORT}
