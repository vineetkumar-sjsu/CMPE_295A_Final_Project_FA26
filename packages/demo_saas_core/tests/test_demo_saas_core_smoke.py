import demo_saas_core


def test_importable() -> None:
    assert demo_saas_core.__version__ == "0.1.0"
