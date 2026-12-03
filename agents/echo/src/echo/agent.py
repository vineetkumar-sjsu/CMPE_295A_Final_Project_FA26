"""The echo fixture agent: one behaviour per failure mode the platform must handle."""

import asyncio
import os
from typing import Literal

from agentmkt import Agent, AgentError, RunContext
from pydantic import BaseModel, Field

HEARTBEAT_TASK = "agentmkt-heartbeat"


class Config(BaseModel):
    message: str = "hello"


class Input(BaseModel):
    behaviour: Literal[
        "ok", "ask", "exception", "crash", "oom", "hang", "sleep", "llm", "tool", "fail_retryable"
    ] = "ok"
    sleep_s: int = Field(default=0, ge=0, le=600)


agent = Agent(config_model=Config, input_model=Input)


def _ok(ctx: RunContext, **extra: object) -> dict[str, object]:
    return {"message": ctx.config.message, "attempt": ctx.run.attempt, **extra}


@agent.run
async def run(ctx: RunContext) -> dict[str, object]:
    behaviour = ctx.input.behaviour
    first = ctx.run.attempt == 1
    ctx.events.log("info", "echo started", behaviour=behaviour, attempt=ctx.run.attempt)

    if behaviour == "ask":
        answer = await ctx.human.ask(
            "echo-ask",
            title="Echo asks",
            prompt="Approve or reject this test question.",
            choices=["approve", "reject"],
        )
        return _ok(ctx, choice=answer.get("choice"))
    if behaviour == "exception":
        raise ValueError("echo raised on purpose")
    if behaviour == "crash" and first:
        os._exit(3)
    if behaviour == "oom" and first:
        hog = []
        while True:
            hog.append(bytearray(16 * 1024 * 1024))
    if behaviour == "hang" and first:
        for task in asyncio.all_tasks():
            if task.get_name() == HEARTBEAT_TASK:
                task.cancel()
        await asyncio.sleep(600)
    if behaviour == "sleep":
        for second in range(ctx.input.sleep_s):
            ctx.events.progress(int(100 * second / max(1, ctx.input.sleep_s)), f"slept {second} s")
            await asyncio.sleep(1)
        ctx.events.progress(100, "done")
    if behaviour == "llm":
        reply = await ctx.llm.chat("mock", [{"role": "user", "content": ctx.config.message}])
        return _ok(ctx, llm=reply.content)
    if behaviour == "tool":
        tickets = await ctx.tools.call("helpdesk.list_tickets", {"status": "open", "limit": 5})
        return _ok(ctx, tickets=len(tickets["tickets"]))
    if behaviour == "fail_retryable" and first:
        raise AgentError("TEMP", "temporary failure on attempt 1", retryable=True)
    return _ok(ctx)
