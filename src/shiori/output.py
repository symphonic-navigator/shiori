"""Printing results for humans and agents."""

from __future__ import annotations

import json
import sys
from typing import Any

PAYLOAD_TOKENS = 300


def cut(payload: Any, full: bool) -> tuple[Any, bool]:
    """The payload, or its beginning as text when it is longer than about 300 tokens."""
    text = payload_text(payload)
    limit = PAYLOAD_TOKENS * 4
    return (payload, False) if full or len(text) <= limit else (text[:limit], True)


def payload_text(payload: Any) -> str:
    return payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)


def indent(text: str, by: str = "   ") -> str:
    return "\n".join(by + line if line else line for line in text.split("\n"))


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def note(message: str) -> None:
    print(message, file=sys.stderr)
