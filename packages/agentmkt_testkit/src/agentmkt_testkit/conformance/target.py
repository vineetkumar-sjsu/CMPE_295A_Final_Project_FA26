"""How the conformance suite creates runs on the broker under test."""

import importlib
import os
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from agentmkt_testkit.fake_broker import FakeBroker, RunSetup
from agentmkt_testkit.sandbox import load_tax_module, load_workspace_class

ENV_VAR = "AGENTMKT_CONFORMANCE_TARGET"


@dataclass(frozen=True)
class RunHandle:
    base_url: str
    token: str
    run_id: str
    agent_slug: str


class ConformanceTarget(Protocol):
    """A broker plus the platform around it, able to create runs for the suite.

    `new_run` must leave the run in state `preparing` (ready for the handshake) with an
    installation whose sandbox workspace has the `default` dataset, and with the mock LLM.
    P2 parameters: `mode`, the installation `policy`, the buyer's `connections` (connector names;
    None = every connector connected) and knowledge `documents` ({filename, content}).
    `answer`/`expire` resolve an input request as the buyer or the deadline would.
    """

    def new_run(
        self,
        *,
        capabilities: Sequence[str],
        agent_slug: str = "conformance-agent",
        input: Any = None,
        config: dict[str, Any] | None = None,
        mode: str = "ready_to_use",
        policy: dict[str, Any] | None = None,
        connections: Sequence[str] | None = None,
        documents: Sequence[dict[str, str]] = (),
    ) -> RunHandle: ...

    def answer(self, run: RunHandle, input_request_id: str, answer: dict[str, Any]) -> None: ...

    def expire(self, run: RunHandle, input_request_id: str) -> None: ...

    def cancel(self, run: RunHandle) -> None: ...

    def close(self) -> None: ...


class FakeBrokerTarget:
    """The default target: one in-process FakeBroker per run."""

    def __init__(self) -> None:
        self._brokers: dict[str, FakeBroker] = {}

    def new_run(
        self,
        *,
        capabilities: Sequence[str],
        agent_slug: str = "conformance-agent",
        input: Any = None,
        config: dict[str, Any] | None = None,
        mode: str = "ready_to_use",
        policy: dict[str, Any] | None = None,
        connections: Sequence[str] | None = None,
        documents: Sequence[dict[str, str]] = (),
    ) -> RunHandle:
        token = uuid.uuid4().hex
        setup = RunSetup(
            agent_slug=agent_slug,
            agent_name="Conformance Agent",
            capabilities=capabilities,
            config=config or {},
            input=input,
            mode=mode,
            policy=policy,
            connections=frozenset(connections) if connections is not None else None,
            documents=list(documents),
            token=token,
            unanswered_expire_s=3600,
        )
        broker = FakeBroker(
            setup, load_workspace_class().from_dataset("default"), tax=load_tax_module()
        )
        broker.start()
        self._brokers[broker.run_id] = broker
        return RunHandle(broker.url, token, broker.run_id, agent_slug)

    def answer(self, run: RunHandle, input_request_id: str, answer: dict[str, Any]) -> None:
        broker = self._brokers[run.run_id]
        for req in broker.input_requests.values():
            if req["id"] == input_request_id:
                req["state"], req["answer"] = "answered", answer
                return
        raise KeyError(input_request_id)

    def expire(self, run: RunHandle, input_request_id: str) -> None:
        self._brokers[run.run_id].expire_request(input_request_id)

    def cancel(self, run: RunHandle) -> None:
        self._brokers[run.run_id].cancel()

    def close(self) -> None:
        for broker in self._brokers.values():
            broker.stop()
        self._brokers.clear()


def load_target() -> ConformanceTarget:
    spec = os.environ.get(ENV_VAR, "")
    if not spec:
        return FakeBrokerTarget()
    module, _, attr = spec.partition(":")
    factory = getattr(importlib.import_module(module), attr or "conformance_target")
    target: ConformanceTarget = factory()
    return target
