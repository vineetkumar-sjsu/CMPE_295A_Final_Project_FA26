"""Embeddings (docs/plan/06 §2.7).

`mock`: for each text, a sha256-seeded standard-normal vector, averaged with the vectors of its
lowercase word tokens (`[a-z0-9]+`, computed the same way) and L2-normalised. Texts sharing words
therefore get similar vectors, which keeps mock knowledge search meaningful.
`fastembed` arrives in P2-NG-03; until then it reports MODEL_UNAVAILABLE.
"""

import hashlib
import re
from functools import lru_cache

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


def embed(texts: list[str], backend: str) -> tuple[list[list[float]], str]:
    if backend == "mock":
        return [mock_embedding(t) for t in texts], MOCK_EMBED_MODEL
    raise EmbeddingsUnavailable(f"embedding backend '{backend}' is not available yet (P2-NG-03)")
