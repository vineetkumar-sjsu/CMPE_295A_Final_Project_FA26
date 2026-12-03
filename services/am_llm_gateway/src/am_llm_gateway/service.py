"""Chat with structured output, routing, cost and budget (docs/plan/06 §2.2-2.6)."""

import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from am_common.errors import ApiError
from am_contracts.llm import (
    BudgetResponse,
    ChatRequest,
    ChatResponse,
    LlmRule,
    ProfileInfo,
    ProfilesResponse,
    ProviderMode,
    Usage,
)
from am_llm_rules import LlmRuleEngine, load_rules_file, mock_usage
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from am_llm_gateway.models_config import MOCK_MODEL, ModelsConfig, Profile
from am_llm_gateway.providers import (
    Provider,
    ProviderRejected,
    ProviderResult,
    ProviderUnavailable,
)
from am_llm_gateway.stores import BudgetStore, RunRulesStore, current_month

log = structlog.get_logger()

SCHEMA_INSTRUCTION = (
    "Respond with a single JSON value that validates against this JSON Schema. "
    "Output only the JSON, no prose, no code fences.\nSchema:\n"
)
REPAIR_INSTRUCTION = "Your output was invalid: {errors}. Return corrected JSON only."
MOCK_LATENCY_MS = 5
_FENCE = re.compile(r"^```(?:json|JSON)?\s*\n?(.*?)\n?```$", re.DOTALL)


class GlobalRules:
    """The rules file `AM_LLM_MOCK_RULES_PATH`, reloaded when it changes on disk."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._mtime: float | None = None
        self._rules: list[LlmRule] = []
        self._warned = False

    def get(self) -> list[LlmRule]:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            if not self._warned:
                log.warning("mock_rules.missing", path=str(self.path))
                self._warned = True
            self._mtime, self._rules = None, []
            return self._rules
        if mtime != self._mtime:
            self._rules = load_rules_file(self.path)
            self._mtime = mtime
            log.info("mock_rules.loaded", path=str(self.path), count=len(self._rules))
        return self._rules


def extract_json(text: str) -> Any:
    """Strip whitespace and an optional ```json fence, then `json.loads` (raises ValueError)."""
    stripped = text.strip()
    m = _FENCE.match(stripped)
    if m:
        stripped = m.group(1).strip()
    return json.loads(stripped)


def _validation_errors(validator: Draft202012Validator, text: str) -> tuple[Any, list[str]]:
    try:
        value = extract_json(text)
    except ValueError as exc:
        return None, [f"not valid JSON: {exc}"]
    errors = sorted(validator.iter_errors(value), key=lambda e: [str(p) for p in e.absolute_path])
    messages = []
    for e in errors:
        path = "/" + "/".join(str(p) for p in e.absolute_path)
        messages.append(f"{path}: {e.message}")
    return value, messages


@dataclass
class _Route:
    provider_name: str  # "mock" | "anthropic" | ...
    model: str


class ChatService:
    def __init__(
        self,
        *,
        mode: str,
        models: ModelsConfig,
        providers: Mapping[str, Provider],
        budget: BudgetStore,
        run_rules: RunRulesStore,
        global_rules: GlobalRules,
    ) -> None:
        self.mode = mode
        self.models = models
        self.providers = providers
        self.budget = budget
        self.run_rules = run_rules
        self.global_rules = global_rules

    # --- routing --------------------------------------------------------------

    def _route(self, profile_name: str) -> _Route:
        profile: Profile | None = self.models.profiles.get(profile_name)
        if profile is None:
            raise ApiError(
                400,
                "UNKNOWN_PROFILE",
                f"Unknown LLM profile '{profile_name}'",
                {"profiles": sorted(self.models.profiles)},
            )
        if self.mode == ProviderMode.mock or profile.provider == "mock":
            return _Route("mock", MOCK_MODEL)
        if profile.provider not in self.providers:
            raise ApiError(
                503,
                "MODEL_UNAVAILABLE",
                f"Provider '{profile.provider}' for profile '{profile_name}' is not configured",
            )
        return _Route(profile.provider, profile.model)

    def profiles(self) -> ProfilesResponse:
        items = []
        for name, profile in self.models.profiles.items():
            mock = self.mode == ProviderMode.mock or profile.provider == "mock"
            model = MOCK_MODEL if mock else profile.model
            price = self.models.price(model)
            items.append(
                ProfileInfo(
                    name=name,
                    provider="mock" if mock else profile.provider,
                    model=model,
                    input_price_micros_per_mtok=price.input,
                    output_price_micros_per_mtok=price.output,
                )
            )
        return ProfilesResponse(mode=ProviderMode(self.mode), profiles=items)

    def budget_status(self) -> BudgetResponse:
        return BudgetResponse(
            month=current_month(),
            spent_micros=self.budget.spent(),
            budget_micros=self.budget.budget_micros,
        )

    # --- provider calls ---------------------------------------------------------

    def _mock_rules(self, req: ChatRequest) -> list[LlmRule]:
        run_id = req.metadata.run_id
        if run_id is not None and self.mode == ProviderMode.mock:  # ignored in real mode
            rules = self.run_rules.get(run_id)
            if rules is not None:
                return rules
        return self.global_rules.get()

    async def _call(
        self,
        route: _Route,
        req: ChatRequest,
        system: str | None,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None,
    ) -> ProviderResult:
        if route.provider_name == "mock":
            full = ([{"role": "system", "content": system}] if system else []) + messages
            completion = LlmRuleEngine(self._mock_rules(req)).complete(full, schema)
            in_tok, out_tok = mock_usage(full, completion.content)
            return ProviderResult(completion.content, in_tok, out_tok)
        provider = self.providers[route.provider_name]
        try:
            return await provider.complete(
                model=route.model,
                system=system,
                messages=messages,
                max_tokens=req.max_tokens,
                temperature=req.temperature,
                json_mode=schema is not None,
            )
        except ProviderUnavailable as exc:
            raise ApiError(503, "MODEL_UNAVAILABLE", str(exc)) from exc
        except ProviderRejected as exc:
            raise ApiError(502, "UPSTREAM_ERROR", str(exc)) from exc

    # --- chat -------------------------------------------------------------------

    async def chat(self, req: ChatRequest) -> ChatResponse:
        route = self._route(req.profile)
        if route.provider_name != "mock" and self.budget.exceeded():
            raise ApiError(
                429,
                "BUDGET_EXCEEDED",
                "The monthly LLM budget is spent",
                self.budget_status().model_dump(),
            )
        schema = req.response_schema
        validator: Draft202012Validator | None = None
        if schema is not None:
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    "response_schema is not a valid JSON Schema",
                    {"errors": [{"path": "/response_schema", "message": exc.message}]},
                ) from exc
            validator = Draft202012Validator(schema)

        system_parts = [m.content for m in req.messages if m.role == "system"]
        if schema is not None:
            system_parts.append(SCHEMA_INSTRUCTION + json.dumps(schema, sort_keys=True))
        system = "\n\n".join(system_parts) or None
        messages = [
            {"role": m.role, "content": m.content} for m in req.messages if m.role != "system"
        ]

        started = time.monotonic()
        result = await self._call(route, req, system, messages, schema)
        input_tokens, output_tokens = result.input_tokens, result.output_tokens
        parsed: Any = None
        content = result.content
        if validator is not None:
            parsed, errors = _validation_errors(validator, content)
            if errors:
                repair = [
                    *messages,
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": REPAIR_INSTRUCTION.format(errors="; ".join(errors[:3])),
                    },
                ]
                second = await self._call(route, req, system, repair, schema)
                input_tokens += second.input_tokens
                output_tokens += second.output_tokens
                content = second.content
                parsed, errors = _validation_errors(validator, content)
                if errors:
                    cost = self.models.cost_micros(route.model, input_tokens, output_tokens)
                    await self._record(route, cost)
                    raise ApiError(
                        422,
                        "STRUCTURED_OUTPUT_INVALID",
                        "Model output did not match the response schema after one repair",
                        {
                            "raw": content,
                            "validation_errors": errors,
                            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
                            "cost_micros": cost,
                            "model": route.model,
                            "provider": route.provider_name,
                        },
                    )
        latency_ms = (
            MOCK_LATENCY_MS
            if route.provider_name == "mock"
            else int((time.monotonic() - started) * 1000)
        )
        cost = self.models.cost_micros(route.model, input_tokens, output_tokens)
        await self._record(route, cost)
        log.info(
            "chat",
            profile=req.profile,
            provider=route.provider_name,
            model=route.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_micros=cost,
            run_id=str(req.metadata.run_id) if req.metadata.run_id else None,
        )
        return ChatResponse(
            content=content,
            parsed=parsed,
            model=route.model,
            provider=route.provider_name,
            usage=Usage(input_tokens=input_tokens, output_tokens=output_tokens),
            cost_micros=cost,
            latency_ms=latency_ms,
        )

    async def _record(self, route: _Route, cost: int) -> None:
        if route.provider_name != "mock":
            await self.budget.add(cost)
