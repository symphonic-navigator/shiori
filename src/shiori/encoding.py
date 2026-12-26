"""Checks on stored vectors that need no numpy."""

from __future__ import annotations

import base64
import binascii


def valid(vector: object, dimensions: int) -> bool:
    if not isinstance(vector, str):
        return False
    try:
        return len(base64.b64decode(vector, validate=True)) == 2 * dimensions
    except (binascii.Error, ValueError):
        return False
