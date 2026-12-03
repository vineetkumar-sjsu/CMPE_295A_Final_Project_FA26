"""SDK conformance suite: the `/sdk/v1` contract (docs/plan/05 §3) as a pytest suite.

It runs against the test kit's FakeBroker by default. To run it against another broker (e.g.
SP's real broker in CI), implement a `ConformanceTarget` (see `target.py`) and point the
`AGENTMKT_CONFORMANCE_TARGET` environment variable at its factory:

    AGENTMKT_CONFORMANCE_TARGET=am_broker.testing:conformance_target \\
        uv run pytest --pyargs agentmkt_testkit.conformance

The factory takes no arguments and returns a `ConformanceTarget`.
"""

from agentmkt_testkit.conformance.target import ConformanceTarget, FakeBrokerTarget, RunHandle

__all__ = ["ConformanceTarget", "FakeBrokerTarget", "RunHandle"]
