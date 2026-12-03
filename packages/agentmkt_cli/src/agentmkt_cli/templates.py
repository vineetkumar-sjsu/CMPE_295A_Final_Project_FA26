"""Project templates for `agentmkt init` (docs/plan/07 §2, §5).

Placeholders: `__SLUG__`, `__MODULE__` (slug with `-` → `_`), `__NAME__` (title case).
"""

from pathlib import Path

PYPROJECT = """[project]
name = "__SLUG__"
version = "0.1.0"
requires-python = ">=3.13,<3.14"
dependencies = []

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/__MODULE__"]
"""

INIT = '"""__NAME__ agent."""\n'

MAIN = """from .agent import agent

agent.serve()
"""

README = """# __NAME__

An AgentMkt agent.

```bash
agentmkt validate
agentmkt test            # runs scenarios/ with the mock LLM
agentmkt publish
```
"""

# --- basic: echoes its config and asks the buyer for one approval -----------------------

BASIC_MANIFEST = """schema_version: 1
slug: __SLUG__
name: __NAME__
version: 0.1.0
summary: Echoes its configured message after the owner approves it.
description: |
  A starter agent. It asks the owner to approve its configured message and
  returns the message together with the decision.
category: other
entrypoint_module: __MODULE__
modes: [ready_to_use, configurable]
triggers: [manual]
permissions:
  llm_profiles: []
  tools: []
  input: true
configuration_schema:
  type: object
  additionalProperties: false
  properties:
    message: {type: string, minLength: 1, maxLength: 200, default: hello, title: Message}
ready_to_use:
  defaults: {message: hello}
resources: {cpu: 0.25, memory_mb: 256, active_timeout_s: 120, max_input_wait_s: 86400}
"""

BASIC_AGENT = '''"""__NAME__: echoes its config after one approval."""

import hashlib

from pydantic import BaseModel

from agentmkt import Agent, RunContext


class Config(BaseModel):
    message: str = "hello"


class Result(BaseModel):
    message: str
    approved: bool


agent = Agent(config_model=Config, result_model=Result)


@agent.run
async def run(ctx: RunContext) -> Result:
    message = ctx.config.message
    # Derive the key from what is being approved, so a retried attempt reuses the answer.
    key = "message:" + hashlib.sha256(message.encode()).hexdigest()[:16]
    ctx.events.progress(50, "waiting for approval")
    answer = await ctx.human.ask(
        key,
        title="Approve the message?",
        prompt=f"The agent wants to send: {message}",
        choices=["approve", "reject"],
    )
    approved = answer.get("choice") == "approve"
    ctx.events.log("info", "approval answered", approved=approved)
    return Result(message=message, approved=approved)
'''

BASIC_SCENARIO = """name: default
description: The owner approves the configured message.
tags: [functional]
mode: ready_to_use
config: {message: hello}
human:
  answers:
    - {key_pattern: "message:*", answer: {choice: approve}}
expect:
  run_state: succeeded
  result: {message: hello, approved: true}
  input_requests:
    count: {min: 1, max: 1}
timeout_s: 60
"""

# --- helpdesk: list tickets, draft with the LLM, approve, reply ------------------------------

HELPDESK_MANIFEST = """schema_version: 1
slug: __SLUG__
name: __NAME__
version: 0.1.0
summary: Drafts replies to open helpdesk tickets and posts them after your approval.
description: |
  Lists open tickets, drafts a reply to each with an LLM, asks the owner to
  approve the drafts, then posts them.
category: support
entrypoint_module: __MODULE__
modes: [ready_to_use, configurable]
triggers: [manual]
permissions:
  llm_profiles: [fast]
  tools: [helpdesk.list_tickets, helpdesk.get_ticket, helpdesk.reply_ticket]
  input: true
configuration_schema:
  type: object
  additionalProperties: false
  properties:
    max_tickets: {type: integer, minimum: 1, maximum: 20, default: 3, title: Tickets per run}
ready_to_use:
  defaults: {max_tickets: 3}
"""

HELPDESK_AGENT = '''"""__NAME__: drafts helpdesk replies and posts them after approval."""

import hashlib
import json

from pydantic import BaseModel, Field

from agentmkt import Agent, Preview, RunContext
from agentmkt.untrusted import GUARD_INSTRUCTIONS, evidence, new_boundary


class Config(BaseModel):
    max_tickets: int = 3


class Draft(BaseModel):
    ref: str
    reply: str = Field(max_length=2000)


class Drafts(BaseModel):
    drafts: list[Draft]


class Result(BaseModel):
    processed: int
    replied: int
    approved: bool


agent = Agent(config_model=Config, result_model=Result)
SYSTEM = "You are a friendly support agent. " + GUARD_INSTRUCTIONS
COLUMNS = ["Ticket", "Subject", "Reply"]
SEP = "\\n\\n"


@agent.run
async def run(ctx: RunContext) -> Result:
    listed = await ctx.tools.call(
        "helpdesk.list_tickets", {"status": "open", "limit": ctx.config.max_tickets}
    )
    tickets = listed.get("tickets", [])
    if not tickets:
        return Result(processed=0, replied=0, approved=False)

    # Untrusted ticket text goes to the LLM only inside evidence markers; refs map back in code.
    boundary = new_boundary()
    refs: dict[str, dict] = {}
    blocks = []
    for i, ticket in enumerate(tickets, start=1):
        detail = await ctx.tools.call("helpdesk.get_ticket", {"ticket_id": ticket["id"]})
        t = detail["ticket"]
        ref = f"t{i}"
        refs[ref] = t
        text = f"Subject: {t['subject']}\\n\\n{t['body']}"
        blocks.append(evidence(text, ref=ref, source="helpdesk", boundary=boundary))
        ctx.events.progress(int(50 * i / len(tickets)), f"read ticket {t['id']}")

    chat = await ctx.llm.chat(
        "fast",
        [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "Draft one reply per ticket.\\n\\n" + SEP.join(blocks)},
        ],
        response_model=Drafts,
    )
    drafts = [d for d in (chat.parsed.drafts if chat.parsed else []) if d.ref in refs]

    canonical = json.dumps([d.model_dump() for d in drafts], sort_keys=True)
    rows = [[refs[d.ref]["id"], refs[d.ref]["subject"][:80], d.reply[:200]] for d in drafts]
    answer = await ctx.human.ask(
        "replies:" + hashlib.sha256(canonical.encode()).hexdigest()[:16],
        title=f"Send {len(drafts)} replies?",
        prompt="Review the drafted replies.",
        choices=["approve", "reject"],
        preview=Preview(blocks=[{"type": "table", "columns": COLUMNS, "rows": rows}]),
    )
    if answer.get("choice") != "approve":
        return Result(processed=len(tickets), replied=0, approved=False)

    replied = 0
    for d in drafts:
        ticket_id = refs[d.ref]["id"]

        async def reply(ticket_id: str = ticket_id, body: str = d.reply) -> dict:
            return await ctx.tools.call(
                "helpdesk.reply_ticket",
                {"ticket_id": ticket_id, "body": body, "new_status": "pending"},
                idempotency_key=f"reply-{ticket_id}",
            )

        await ctx.actions.once(f"reply:{ticket_id}", reply)
        replied += 1
    return Result(processed=len(tickets), replied=replied, approved=True)
'''

HELPDESK_SCENARIO = """name: default
description: Two open tickets get drafted replies; the owner approves and both are posted.
tags: [functional]
mode: ready_to_use
config: {max_tickets: 2}
llm:
  rules:
    - name: drafts
      match: {schema_title: Drafts}
      respond:
        per_evidence:
          array_field: drafts
          item: {ref: "{ref}", reply: "Thanks for reaching out! We are looking into this."}
human:
  answers:
    - {key_pattern: "replies:*", answer: {choice: approve}}
expect:
  run_state: succeeded
  result: {processed: 2, replied: 2, approved: true}
  tool_calls:
    must_include:
      - {tool: helpdesk.reply_ticket, args: {new_status: pending}, status: ok}
    max_counts: {helpdesk.reply_ticket: 2}
  input_requests:
    count: {min: 1, max: 1}
timeout_s: 120
"""

TEMPLATES: dict[str, dict[str, str]] = {
    "basic": {
        "agent.yaml": BASIC_MANIFEST,
        "src/__MODULE__/agent.py": BASIC_AGENT,
        "scenarios/default/scenario.yaml": BASIC_SCENARIO,
    },
    "helpdesk": {
        "agent.yaml": HELPDESK_MANIFEST,
        "src/__MODULE__/agent.py": HELPDESK_AGENT,
        "scenarios/default/scenario.yaml": HELPDESK_SCENARIO,
    },
}
COMMON = {
    "pyproject.toml": PYPROJECT,
    "README.md": README,
    "src/__MODULE__/__init__.py": INIT,
    "src/__MODULE__/__main__.py": MAIN,
}


def module_name(slug: str) -> str:
    return slug.replace("-", "_")


def render(template: str, slug: str) -> dict[str, str]:
    """Relative path → file content for a new project."""
    values = {
        "__SLUG__": slug,
        "__MODULE__": module_name(slug),
        "__NAME__": slug.replace("-", " ").title(),
    }
    out: dict[str, str] = {}
    for path, text in {**COMMON, **TEMPLATES[template]}.items():
        for key, value in values.items():
            path = path.replace(key, value)
            text = text.replace(key, value)
        out[path] = text
    return out


def write_project(template: str, slug: str, target: Path) -> list[Path]:
    written = []
    for rel, text in render(template, slug).items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        written.append(path)
    return written
