"""Profiles and prices from `config/models.yaml` (docs/plan/06 §2.2)."""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

MOCK_MODEL = "mock-1"


@dataclass(frozen=True)
class Profile:
    name: str
    provider: str
    model: str


@dataclass(frozen=True)
class Price:
    input: int  # micro-dollars per 1M input tokens
    output: int  # micro-dollars per 1M output tokens


@dataclass(frozen=True)
class ModelsConfig:
    profiles: dict[str, Profile]
    prices: dict[str, Price]

    def price(self, model: str) -> Price:
        return self.prices.get(model, Price(0, 0))

    def cost_micros(self, model: str, input_tokens: int, output_tokens: int) -> int:
        """`ceil(input_tokens * in_price / 1e6 + output_tokens * out_price / 1e6)`."""
        p = self.price(model)
        return math.ceil(input_tokens * p.input / 1e6 + output_tokens * p.output / 1e6)


def parse_models(data: dict[str, Any]) -> ModelsConfig:
    profiles = {
        str(name): Profile(name=str(name), provider=str(p["provider"]), model=str(p["model"]))
        for name, p in (data.get("profiles") or {}).items()
    }
    prices = {
        str(model): Price(input=int(p.get("input", 0)), output=int(p.get("output", 0)))
        for model, p in (data.get("prices") or {}).items()
    }
    return ModelsConfig(profiles=profiles, prices=prices)


def load_models(path: Path) -> ModelsConfig:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping with 'profiles' and 'prices'")
    return parse_models(data)
