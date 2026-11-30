"""End-to-end fixtures (owner: VK). Tests run against the stack started by `make up`."""

import sys
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # makes `import helpers` work

from helpers import BASE_URL, Session


@pytest.fixture
def client() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=BASE_URL, timeout=10) as c:
        yield c


@pytest.fixture
def session() -> Iterator[Session]:
    s = Session()
    yield s
    s.http.close()
