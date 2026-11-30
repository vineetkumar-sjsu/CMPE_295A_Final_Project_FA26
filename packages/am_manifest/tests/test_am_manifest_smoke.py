import am_manifest


def test_importable() -> None:
    assert am_manifest.__version__ == "0.1.0"
