"""Embeddings (docs/plan/06 §2.7).

`mock`: for each text, a sha256-seeded standard-normal vector, averaged with the vectors of its
lowercase word tokens (`[a-z0-9]+`, computed the same way) and L2-normalised. Texts sharing words
therefore get similar vectors, which keeps mock knowledge search meaningful.
`fastembed`: `fastembed.TextEmbedding("BAAI/bge-small-en-v1.5")` (optional extra `fastembed`),
cached under `<AM_DATA_DIR>/llm-gateway/models`, loaded once per process and shared by threads.
"""

import hashlib
import importlib
import re
import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from am_contracts.llm import EMBEDDING_DIM
from numpy.typing import NDArray

MOCK_EMBED_MODEL = "mock-embed-384"
FASTEMBED_MODEL = "BAAI/bge-small-en-v1.5"
_TOKEN = re.compile(r"[a-z0-9]+")


class EmbeddingsUnavailable(Exception):
    pass


@lru_cache(maxsize=4096)
def _hash_vector(text: str) -> NDArray[np.float64]:
    seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
    vec = np.random.default_rng(seed).standard_normal(EMBEDDING_DIM)
    vec.setflags(write=False)
    return vec


def _normalise(vec: NDArray[np.float64]) -> NDArray[np.float64]:
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 0 else vec


def mock_embedding(text: str) -> list[float]:
    vectors = [_normalise(_hash_vector(text))]
    vectors += [_normalise(_hash_vector(token)) for token in _TOKEN.findall(text.lower())]
    return [float(x) for x in _normalise(np.mean(vectors, axis=0))]


def _default_fastembed_factory(cache_dir: Path | None) -> Any:
    try:
        fastembed = importlib.import_module("fastembed")
    except ImportError as exc:
        raise EmbeddingsUnavailable(
            "the fastembed backend needs the llm-gateway extra 'fastembed' "
            "(uv sync --extra fastembed); set AM_EMBED_BACKEND=mock otherwise"
        ) from exc
    kwargs: dict[str, Any] = {"cache_dir": str(cache_dir)} if cache_dir is not None else {}
    return fastembed.TextEmbedding(FASTEMBED_MODEL, **kwargs)


#: Builds the fastembed model; replaced in tests with a fake.
fastembed_factory: Callable[[Path | None], Any] = _default_fastembed_factory
_model: Any = None
_model_lock = threading.Lock()
_embed_lock = threading.Lock()


def _fastembed_model(cache_dir: Path | None) -> Any:
    global _model
    with _model_lock:
        if _model is None:
            if cache_dir is not None:
                cache_dir.mkdir(parents=True, exist_ok=True)
            try:
                _model = fastembed_factory(cache_dir)
            except EmbeddingsUnavailable:
                raise
            except Exception as exc:  # download or onnxruntime failure
                raise EmbeddingsUnavailable(f"fastembed model failed to load: {exc}") from exc
        return _model


def reset_fastembed() -> None:
    """Forget the loaded model (tests)."""
    global _model
    with _model_lock:
        _model = None


def fastembed_embeddings(texts: list[str], cache_dir: Path | None = None) -> list[list[float]]:
    model = _fastembed_model(cache_dir)
    with _embed_lock:  # one inference at a time; onnxruntime already uses all cores
        raw = list(model.embed(texts))
    out = []
    for vec in raw:
        arr = _normalise(np.asarray(vec, dtype=np.float64))
        if arr.shape != (EMBEDDING_DIM,):
            raise EmbeddingsUnavailable(f"fastembed returned {arr.shape} vectors; expected 384")
        out.append([float(v) for v in arr])
    return out


def embed(
    texts: list[str], backend: str, *, cache_dir: Path | None = None
) -> tuple[list[list[float]], str]:
    """Blocking; the route runs it in a thread (`asyncio.to_thread`)."""
    if backend == "mock":
        return [mock_embedding(t) for t in texts], MOCK_EMBED_MODEL
    if backend == "fastembed":
        return fastembed_embeddings(texts, cache_dir), FASTEMBED_MODEL
    raise EmbeddingsUnavailable(f"unknown embedding backend '{backend}'")
