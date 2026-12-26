"""Errors that say what happened, where, and what to do next."""

from __future__ import annotations

FAILED = 1  # a check or an evaluation failed
USAGE = 2  # wrong usage or configuration
PROVIDER = 3  # provider unreachable or refused
CHUNKER = 4  # a chunker failed


class ShioriError(Exception):
    code = USAGE

    def __init__(self, message: str, next_step: str, code: int | None = None):
        super().__init__(message)
        self.next_step = next_step
        if code is not None:
            self.code = code


class ChunkerError(ShioriError):
    code = CHUNKER


class ProviderError(ShioriError):
    """The provider can't be used right now: no key, no network, an error status."""

    code = PROVIDER


class SpaceMismatch(ShioriError):
    """The provider answers, but its vectors belong to another space."""

    code = PROVIDER
