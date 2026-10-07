"""Fixtures for the conformance suite (see this package's docstring)."""

from collections.abc import Callable, Iterator, Sequence
from typing import Any

import httpx
import pytest

from agentmkt_testkit.conformance.target import ConformanceTarget, RunHandle, load_target

CAPS = (
    "llm:mock",
    "tool:helpdesk.list_tickets",
    "tool:helpdesk.get_ticket",
    "tool:helpdesk.reply_ticket",
    "input:ask",
)


class Sdk:
    """A raw `/sdk/v1` client bound to one run."""

    def __init__(self, run: RunHandle):
        self.run = run
        self.http = httpx.Client(
            base_url=run.base_url, headers={"Authorization": f"Bearer {run.token}"}, timeout=40
        )

    def post(self, path: str, body: Any = None, **kw: Any) -> httpx.Response:
        return self.http.post(path, json=body if body is not None else {}, **kw)

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.http.get(path, **kw)

    def handshake(self) -> dict[str, Any]:
        r = self.post(
            "/sdk/v1/handshake",
            {"protocol": "v1", "sdk_version": "conformance", "agent_slug": self.run.agent_slug},
        )
        assert r.status_code == 200, r.text
        data: dict[str, Any] = r.json()
        return data


@pytest.fixture(scope="module")
def target() -> Iterator[ConformanceTarget]:
    t = load_target()
    yield t
    t.close()


@pytest.fixture
def new_sdk(target: ConformanceTarget) -> Iterator[Callable[..., Sdk]]:
    clients: list[Sdk] = []

    def make(capabilities: Sequence[str] = CAPS, *, handshake: bool = True, **kw: Any) -> Sdk:
        sdk = Sdk(target.new_run(capabilities=capabilities, **kw))
        clients.append(sdk)
        if handshake:
            sdk.handshake()
        return sdk

    yield make
    for c in clients:
        c.http.close()


@pytest.fixture
def sdk(new_sdk: Callable[..., Sdk]) -> Sdk:
    return new_sdk()
