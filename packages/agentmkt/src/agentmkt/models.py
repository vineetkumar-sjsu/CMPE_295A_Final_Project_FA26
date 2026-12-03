"""Public SDK data models (docs/plan/07 §3.1, §3.4)."""

import json
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

PREVIEW_MAX_BLOCKS = 10
PREVIEW_MAX_BYTES = 32 * 1024


class RunInfo(BaseModel):
    """Facts about the current run (frozen)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    id: str
    attempt: int
    trigger: str
    installation_id: str
    agent_slug: str
    agent_version: str
    created_at: datetime
    parent_run_id: str | None = None
    mode: str


class ChatResult[T](BaseModel):
    content: str
    parsed: T | None = None
    model: str
    input_tokens: int
    output_tokens: int
    cost_micros: int


class Passage(BaseModel):
    ref: str
    document_name: str
    text: str
    score: float


# --- approval-card previews (07 §3.4) ----------------------------------------


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TextBlock(_Block):
    type: Literal["text"] = "text"
    text: str = Field(max_length=4000)


class KvItem(_Block):
    label: str
    value: str


class KvBlock(_Block):
    type: Literal["kv"] = "kv"
    items: list[KvItem] = Field(max_length=30)


class TableBlock(_Block):
    type: Literal["table"] = "table"
    columns: list[str] = Field(max_length=8)
    rows: list[list[str]] = Field(max_length=50)

    @model_validator(mode="after")
    def _row_width(self) -> Self:
        for i, row in enumerate(self.rows):
            if len(row) != len(self.columns):
                raise ValueError(f"row {i} has {len(row)} cells; expected {len(self.columns)}")
        return self


class EvidenceBlock(_Block):
    type: Literal["evidence"] = "evidence"
    source: str
    ref: str
    text: str = Field(max_length=4000)


PreviewBlock = Annotated[
    TextBlock | KvBlock | TableBlock | EvidenceBlock, Field(discriminator="type")
]


class Preview(_Block):
    """What the buyer sees on an approval card: at most 10 blocks, ≤ 32 KiB serialised."""

    blocks: list[PreviewBlock] = Field(min_length=1, max_length=PREVIEW_MAX_BLOCKS)

    @model_validator(mode="after")
    def _size(self) -> Self:
        size = len(json.dumps(self.model_dump(mode="json")).encode())
        if size > PREVIEW_MAX_BYTES:
            raise ValueError(f"preview is {size} bytes; the limit is {PREVIEW_MAX_BYTES}")
        return self


def choices_schema(choices: list[str]) -> dict[str, Any]:
    """The answer schema for a multiple-choice question (07 §3.4)."""
    return {
        "type": "object",
        "x-ui": "choices",
        "required": ["choice"],
        "additionalProperties": False,
        "properties": {
            "choice": {"type": "string", "enum": list(choices)},
            "comment": {"type": "string", "maxLength": 1000},
        },
    }


__all__ = [
    "ChatResult",
    "EvidenceBlock",
    "KvBlock",
    "KvItem",
    "Passage",
    "Preview",
    "PreviewBlock",
    "RunInfo",
    "TableBlock",
    "TextBlock",
    "choices_schema",
]
