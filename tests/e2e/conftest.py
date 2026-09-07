"""End-to-end test helpers (owner: VK). Tests run against the stack started by `make up`."""

import os

import httpx
import pytest

BASE_URL = os.environ.get("AM_BASE_URL", "http://localhost:8080")


@pytest.fixture
def client() -> httpx.Client:
    with httpx.Client(base_url=BASE_URL, timeout=10) as c:
        yield c
