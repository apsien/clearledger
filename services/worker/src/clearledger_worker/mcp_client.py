"""Typed ERP & Bank MCP client adapters for the ClearLedger Tier-2 Worker."""

from __future__ import annotations

import json
from typing import Any, Protocol

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


class ErpMcpClient(Protocol):
    """Async protocol for invoking the 13 ClearLedger ERP & Bank MCP tools."""

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class StreamableHttpErpMcpClient:
    """Official MCP Streamable HTTP client talking to services/erp-mcp with Bearer auth."""

    def __init__(self, *, url: str, bearer_token: str, timeout_seconds: float = 30.0) -> None:
        self._url = url
        self._bearer_token = bearer_token
        self._timeout = timeout_seconds

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._bearer_token}"}
        async with httpx2.AsyncClient(headers=headers, timeout=self._timeout) as http_client:
            async with streamable_http_client(self._url, http_client=http_client) as (
                read_stream,
                write_stream,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments)
                    if result.is_error:
                        msg = f"MCP tool '{name}' returned error: {result.content}"
                        raise RuntimeError(msg)
                    if isinstance(result.structured_content, dict):
                        return dict(result.structured_content)
                    for item in result.content:
                        text_val = getattr(item, "text", None)
                        if isinstance(text_val, str):
                            parsed = json.loads(text_val)
                            if isinstance(parsed, dict):
                                return parsed
                    return {}


class InProcessErpMcpClient:
    """Direct async adapter around a local ErpToolset instance for tests and local helpers."""

    def __init__(self, toolset: Any) -> None:
        self._toolset = toolset

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        fn = getattr(self._toolset, name, None)
        if fn is None or not callable(fn):
            raise ValueError(f"Unknown ERP MCP tool: {name}")
        result = fn(**arguments)
        if not isinstance(result, dict):
            raise TypeError(f"Tool '{name}' did not return a dict.")
        return result
