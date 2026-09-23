"""Deterministic mock-LLM rule engine shared by llm-gateway and the test kit (docs/plan/06 §2.5)."""

from am_llm_rules.engine import (
    Evidence,
    LlmRuleEngine,
    MockCompletion,
    find_evidence,
    load_rules_file,
    minimal_instance,
    mock_usage,
)

__version__ = "0.1.0"

__all__ = [
    "Evidence",
    "LlmRuleEngine",
    "MockCompletion",
    "find_evidence",
    "load_rules_file",
    "minimal_instance",
    "mock_usage",
]
