"""Local test kit for agents: FakeBroker, scenario runner, assertions, conformance suite
(docs/plan/07 §6, contract I-14)."""

from am_llm_rules import LlmRuleEngine

from agentmkt_testkit.assertions import Evaluation, evaluate_scenario
from agentmkt_testkit.fake_broker import FakeBroker, RunSetup
from agentmkt_testkit.runner import ScenarioOutcome, run_project, run_scenario
from agentmkt_testkit.scenarios import ScenarioError, list_scenarios, load_scenario

__version__ = "0.1.0"

__all__ = [
    "Evaluation",
    "FakeBroker",
    "LlmRuleEngine",
    "RunSetup",
    "ScenarioError",
    "ScenarioOutcome",
    "evaluate_scenario",
    "list_scenarios",
    "load_scenario",
    "run_project",
    "run_scenario",
]
