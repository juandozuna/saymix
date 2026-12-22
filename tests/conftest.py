from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client
from mcp_types import CallToolResult
from simulator import Simulator

from x32_mcp.console import Console
from x32_mcp.osc import OscLink


@pytest.fixture
def sim() -> Iterator[Simulator]:
    with Simulator() as simulator:
        yield simulator


@pytest.fixture
def console(sim: Simulator, tmp_path: Path) -> Iterator[Console]:
    link = OscLink(sim.host, sim.port, timeout=0.25, retries=3)
    yield Console(link, tmp_path / "data")
    link.close()


class McpClient:
    """Synchronous wrapper around an in-memory mcp Client, run on its own event loop thread."""

    def __init__(self, server: Any) -> None:
        self._server = server
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._client: Client | None = None
        self._stop: asyncio.Event | None = None
        self._thread = threading.Thread(target=self._loop.run_until_complete, args=(self._main(),), daemon=True)
        self._thread.start()
        self._ready.wait(15)
        if self._error:
            raise self._error

    async def _main(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with Client(self._server) as client:
                self._client = client
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:  # noqa: BLE001 - handed to the test thread
            self._error = exc
        finally:
            self._ready.set()

    def _run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(60)

    @property
    def instructions(self) -> str | None:
        assert self._client is not None
        return self._client.instructions

    def tools(self) -> list[Any]:
        assert self._client is not None
        return self._run(self._client.list_tools()).tools

    def call(self, tool: str, **arguments: Any) -> CallToolResult:
        assert self._client is not None
        return self._run(self._client.call_tool(tool, arguments))

    def close(self) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)


def result_text(result: CallToolResult) -> str:
    return "\n".join(getattr(block, "text", "") for block in result.content)


def result_data(result: CallToolResult) -> Any:
    """Structured content (unwrapping a lone 'result' key) or the JSON in the first text block."""
    data = result.structured_content
    if data is None:
        data = json.loads(result_text(result))
    return data["result"] if isinstance(data, dict) and set(data) == {"result"} else data


@pytest.fixture
def client(console: Console) -> Iterator[McpClient]:
    from x32_mcp.server import build_server

    mcp_client = McpClient(build_server(console))
    yield mcp_client
    mcp_client.close()
