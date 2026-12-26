"""Vectors as text: float16, little-endian, Base64."""

from __future__ import annotations

import base64

import numpy as np


def shorten(full: np.ndarray, dimensions: int) -> np.ndarray:
    """The first values of each row, scaled to length 1."""
    cut = np.asarray(full, dtype=np.float32)[:, :dimensions]
    norms = np.linalg.norm(cut, axis=1, keepdims=True)
    return cut / np.where(norms > 0, norms, 1)


def encode(rows: np.ndarray) -> list[str]:
    return [base64.b64encode(r.astype("<f2").tobytes()).decode("ascii") for r in rows]


def decode(vectors: list[str]) -> np.ndarray:
    data = b"".join(base64.b64decode(v) for v in vectors)
    rows = np.frombuffer(data, dtype="<f2").reshape(len(vectors), -1).astype(np.float32)
    return np.nan_to_num(rows)
