"""P1-SP-04 acceptance: NG's SDK conformance suite passes against the real broker."""

import os
import subprocess
import sys


def test_sdk_conformance_suite_passes_against_the_real_broker() -> None:
    env = {**os.environ, "AGENTMKT_CONFORMANCE_TARGET": "am_broker.testing:conformance_target"}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--pyargs",
            "agentmkt_testkit.conformance",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:randomly",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
