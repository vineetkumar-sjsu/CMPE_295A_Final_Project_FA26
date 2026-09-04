import agentmkt_cli


def test_importable() -> None:
    assert agentmkt_cli.__version__ == "0.1.0"
