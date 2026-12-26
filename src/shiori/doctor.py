"""`shiori doctor`: is everything there to sync and search?"""

from __future__ import annotations

import time
from pathlib import Path

from . import __version__
from .config import load
from .errors import ShioriError
from .files import SHIORI, find_root, is_ignored
from .models import MODELS
from .space import FILE, PROBES, read_space, require_fit, require_same_model


def doctor(start: Path) -> tuple[list[str], int]:
    """The findings as lines, and the exit code."""
    lines = [f"ok    shiori {__version__}"]
    code = 0

    def fail(e: ShioriError) -> None:
        nonlocal code
        code = code or e.code
        lines.append(f"FAIL  {e}\n      next: {e.next_step}")

    config = space = None
    model = MODELS["qwen3-embedding-8b"]
    try:
        root = find_root(start)
    except ShioriError as e:
        lines.append(f"note  {e} {e.next_step}")
    else:
        try:
            config = load(root)
            model = config.model
            chunkers = ", ".join(dict.fromkeys(s.chunker for s in config.sources))
            lines.append(f"ok    configuration: {len(config.sources)} sources, chunkers {chunkers}")
            space = read_space(config)
            if space:
                require_fit(space, config)
                lines.append(f"ok    vector space: {config.space}, verified with {', '.join(space.providers)}")
            else:
                lines.append(f"note  {FILE} doesn't exist yet: run `shiori sync`")
            if is_ignored(root, f"{SHIORI}/vectors/x.json"):
                lines.append("note  vectors are not committed: Git ignores .shiori/vectors/")
        except ShioriError as e:
            fail(e)
            space = None

    from .providers import Client

    try:
        with Client(model, patient=False) as client:
            lines.append(f"ok    provider: {client.provider.name} at {client.provider.url}, {client.access.how}")
            started = time.monotonic()
            vectors = client.embed([t for t, _ in space.probes] if space else list(PROBES))
            lines.append(f"ok    model {client.model_name} answers in {time.monotonic() - started:.1f} s")
            if space:
                value = require_same_model(space, vectors, client.provider.name)
                lines.append(f"ok    same vector space as the vectors here: agreement {value:.3f}")
    except ShioriError as e:
        fail(e)
    return lines, code
