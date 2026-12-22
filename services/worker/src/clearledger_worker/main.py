"""FastAPI entrypoint, durable AsyncPostgresSaver lifecycle, and SQS worker service."""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from clearledger_core.aws import ArtifactStore, AwsSettings
from clearledger_core.config import ServiceSettings
from clearledger_core.db import create_session_factory, create_sync_engine
from clearledger_core.gateway_client import GatewayClient, GatewayClientSettings
from clearledger_core.health import create_service_app
from clearledger_worker.config import WorkerSettings
from clearledger_worker.consumer import WorkerRunner
from clearledger_worker.graph import GraphRuntimeDeps, build_tier2_graph
from clearledger_worker.mcp_client import ErpMcpClient, StreamableHttpErpMcpClient
from clearledger_worker.shadow import ShadowRunner

logger = logging.getLogger("clearledger.worker")


class ProcessExceptionRequest(BaseModel):
    """Optional parameters for triggering Tier-2 processing on one exception."""

    rollout_mode: Literal["shadow", "hitl_copilot", "auto_post"] | None = None
    variant: Literal["champion", "challenger"] = "champion"


class ResumeExceptionRequest(BaseModel):
    """Verified human approval/rejection decision forwarded by services/api."""

    decision: Literal["approve", "reject", "escalate"]
    approver: str = Field(min_length=1, max_length=128)
    approver_role: str = Field(min_length=1, max_length=32)
    notes: str = Field(default="", max_length=1000)


class WorkerActionResponse(BaseModel):
    """Result of processing or resuming a Tier-2 LangGraph exception workflow."""

    exception_id: str
    thread_id: str
    paused_for_hitl: bool
    status: str
    effective_action: str | None = None
    posted_je_id: str | None = None
    dispute_memo_id: str | None = None
    s3_bundle_key: str | None = None
    evidence_hash: str | None = None


def _require_worker_key(
    request: Request,
    x_worker_key: Annotated[str | None, Header(alias="X-Worker-Key")] = None,
) -> None:
    expected: str = request.app.state.worker_settings.worker_api_key
    if not x_worker_key or not hmac.compare_digest(x_worker_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Worker-Key header.",
        )


async def _ensure_runner(fastapi_app: FastAPI) -> WorkerRunner:
    runner: WorkerRunner | None = fastapi_app.state.runner
    if runner is not None:
        return runner

    cfg: WorkerSettings = fastapi_app.state.worker_settings
    aws_cfg: AwsSettings = fastapi_app.state.aws_settings

    engine = fastapi_app.state.db_engine
    if engine is None:
        engine = create_sync_engine(cfg.database_url)
        fastapi_app.state.db_engine = engine
    session_factory = create_session_factory(engine)

    checkpointer: BaseCheckpointSaver[Any] | None = fastapi_app.state.checkpointer
    if checkpointer is None:
        pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
            conninfo=cfg.psycopg_conninfo(),
            max_size=5,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            open=False,
        )
        await pool.open()
        pg_saver = AsyncPostgresSaver(pool)
        await pg_saver.setup()
        fastapi_app.state.pg_pool = pool
        fastapi_app.state.checkpointer = pg_saver
        checkpointer = pg_saver

    erp_mcp: ErpMcpClient = fastapi_app.state.erp_mcp or StreamableHttpErpMcpClient(
        url=cfg.erp_mcp_url,
        bearer_token=cfg.erp_mcp_token,
    )
    gw_client: GatewayClient | None = fastapi_app.state.gateway_client
    if gw_client is None and fastapi_app.state.use_gateway:
        gw_client = GatewayClient(
            GatewayClientSettings(
                gateway_url=cfg.gateway_url,
                gateway_api_key=cfg.gateway_api_key,
            )
        )
    artifact_store: ArtifactStore | None = fastapi_app.state.artifact_store
    if artifact_store is None and fastapi_app.state.enable_s3:
        artifact_store = ArtifactStore(aws_cfg)

    deps = GraphRuntimeDeps(
        session_factory=session_factory,
        erp_mcp=erp_mcp,
        approval_secret=cfg.erp_mcp_approval_secret,
        graph_version=cfg.graph_version,
        gateway_client=gw_client,
        artifact_store=artifact_store,
    )
    graph = build_tier2_graph(deps, checkpointer=checkpointer)
    runner = WorkerRunner(graph=graph, deps=deps, aws_settings=aws_cfg)
    shadow_runner = ShadowRunner(
        champion_graph=graph,
        deps=deps,
        challenger_graph=fastapi_app.state.challenger_graph,
        challenger_version=cfg.challenger_graph_version,
        aws_settings=aws_cfg,
    )
    fastapi_app.state.runner = runner
    fastapi_app.state.shadow_runner = shadow_runner
    return runner


def create_worker_app(
    *,
    service_settings: ServiceSettings | None = None,
    worker_settings: WorkerSettings | None = None,
    aws_settings: AwsSettings | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    erp_mcp: ErpMcpClient | None = None,
    gateway_client: GatewayClient | None = None,
    artifact_store: ArtifactStore | None = None,
    challenger_graph: Any | None = None,
    use_gateway: bool = True,
    enable_s3: bool = True,
) -> FastAPI:
    """Build the ClearLedger Worker app with durable LangGraph checkpoints and SQS consumer."""
    cfg = worker_settings or WorkerSettings()
    aws_cfg = aws_settings or AwsSettings()

    @asynccontextmanager
    async def _lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        poll_task: asyncio.Task[None] | None = None
        if cfg.worker_sqs_enabled or cfg.worker_shadow_sqs_enabled:

            async def _poll_loop() -> None:
                while True:
                    try:
                        runner = await _ensure_runner(fastapi_app)
                        if cfg.worker_sqs_enabled:
                            await runner.poll_sqs_once(
                                max_messages=cfg.worker_max_messages,
                                wait_seconds=cfg.worker_poll_wait_seconds,
                            )
                        if cfg.worker_shadow_sqs_enabled:
                            shadow_runner: ShadowRunner | None = fastapi_app.state.shadow_runner
                            if shadow_runner is not None:
                                try:
                                    await shadow_runner.poll_shadow_sqs_once(
                                        max_messages=cfg.worker_max_messages,
                                        wait_seconds=1,
                                    )
                                except Exception:
                                    logger.exception("Isolated shadow SQS poll error")
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("SQS background poll error")
                    await asyncio.sleep(1.0)

            poll_task = asyncio.create_task(_poll_loop())

        try:
            yield
        finally:
            if poll_task is not None:
                poll_task.cancel()
                with suppress(asyncio.CancelledError):
                    await poll_task
            pool: AsyncConnectionPool[Any] | None = getattr(fastapi_app.state, "pg_pool", None)
            if pool is not None:
                await pool.close()
            engine = getattr(fastapi_app.state, "db_engine", None)
            if engine is not None:
                engine.dispose()

    app = create_service_app(
        service_name="worker",
        title="ClearLedger Worker",
        settings=service_settings,
        lifespan=_lifespan,
    )

    app.state.worker_settings = cfg
    app.state.aws_settings = aws_cfg
    app.state.db_engine = None
    app.state.pg_pool = None
    app.state.checkpointer = checkpointer
    app.state.erp_mcp = erp_mcp
    app.state.gateway_client = gateway_client
    app.state.artifact_store = artifact_store
    app.state.challenger_graph = challenger_graph
    app.state.use_gateway = use_gateway
    app.state.enable_s3 = enable_s3
    app.state.runner = None
    app.state.shadow_runner = None

    @app.post(
        "/internal/exceptions/{exception_id}/process",
        response_model=WorkerActionResponse,
        tags=["worker"],
        dependencies=[Depends(_require_worker_key)],
    )
    async def process_exception_endpoint(
        exception_id: UUID,
        request: Request,
        body: ProcessExceptionRequest | None = None,
    ) -> WorkerActionResponse:
        req = body or ProcessExceptionRequest()
        runner = await _ensure_runner(request.app)
        try:
            out = await runner.process_exception(
                exception_id,
                rollout_mode=req.rollout_mode,
                variant=req.variant,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return WorkerActionResponse(**out)

    @app.post(
        "/internal/exceptions/{exception_id}/resume",
        response_model=WorkerActionResponse,
        tags=["worker"],
        dependencies=[Depends(_require_worker_key)],
    )
    async def resume_exception_endpoint(
        exception_id: UUID,
        body: ResumeExceptionRequest,
        request: Request,
    ) -> WorkerActionResponse:
        runner = await _ensure_runner(request.app)
        try:
            out = await runner.resume_exception(
                exception_id,
                decision=body.decision,
                approver=body.approver,
                approver_role=body.approver_role,
                notes=body.notes,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return WorkerActionResponse(**out)

    @app.post(
        "/internal/sqs/poll-once",
        tags=["worker"],
        dependencies=[Depends(_require_worker_key)],
    )
    async def poll_sqs_once_endpoint(request: Request) -> dict[str, int]:
        runner = await _ensure_runner(request.app)
        processed = await runner.poll_sqs_once(
            max_messages=cfg.worker_max_messages,
            wait_seconds=1,
        )
        return {"processed": processed}

    @app.post(
        "/internal/shadow/{exception_id}/evaluate",
        tags=["shadow"],
        dependencies=[Depends(_require_worker_key)],
    )
    async def evaluate_shadow_endpoint(
        exception_id: UUID,
        request: Request,
    ) -> dict[str, Any]:
        await _ensure_runner(request.app)
        shadow_runner: ShadowRunner = request.app.state.shadow_runner
        return await shadow_runner.evaluate_exception(exception_id)

    @app.post(
        "/internal/sqs/poll-shadow-once",
        tags=["shadow"],
        dependencies=[Depends(_require_worker_key)],
    )
    async def poll_shadow_sqs_once_endpoint(request: Request) -> dict[str, int]:
        await _ensure_runner(request.app)
        shadow_runner: ShadowRunner = request.app.state.shadow_runner
        evaluated = await shadow_runner.poll_shadow_sqs_once(
            max_messages=cfg.worker_max_messages,
            wait_seconds=1,
        )
        return {"evaluated": evaluated}

    return app


app = create_worker_app()
