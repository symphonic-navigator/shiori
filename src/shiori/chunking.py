"""Turning files into chunks, with built-in chunkers and the project's own scripts."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .builtin import BUILTIN
from .config import Config, Source
from .errors import ChunkerError
from .files import SHIORI, Unreadable, read_text
from .models import estimate_tokens

TIMEOUT = 60.0  # seconds a script may take for all files of its source
ONE_FILE_TIMEOUT = 10.0  # and for a single one, when looking for the culprit
CULPRITS = 5  # how many culprits to name before stopping


@dataclass(frozen=True)
class Chunk:
    path: str
    anchor: str
    embed: str
    payload: Any
    line: int | None
    hash: str


@dataclass
class Collected:
    chunks: dict[str, list[Chunk]] = field(default_factory=dict)  # files with at least one chunk
    failed: dict[str, str] = field(default_factory=dict)  # unusable files; their shards stay
    skipped: list[str] = field(default_factory=list)  # files of scripts, with --no-exec
    notices: list[str] = field(default_factory=list)

    @property
    def kept(self) -> set[str]:
        """Files that exist but couldn't be compared."""
        return {*self.failed, *self.skipped}


def hash_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class _Bad(Exception):
    """A script failed, or printed something invalid."""


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def _chunk(row: Any, paths: set[str]) -> Chunk | tuple[str, str]:
    """One output row as a chunk, or as (path, error)."""
    if not isinstance(row, dict):
        raise _Bad("every line must be a JSON object")
    path = row.get("path")
    if path not in paths:
        raise _Bad(f"`path` must be the path of an input file, not {path!r}")
    if "error" in row:
        return path, str(row["error"])
    if unknown := row.keys() - {"path", "anchor", "embed", "payload", "line"}:
        raise _Bad(f"unknown field `{min(unknown)}`; known: path, anchor, embed, payload, line")
    for key in ("anchor", "embed"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise _Bad(f"`{key}` must be a text that isn't empty, not {row.get(key)!r}")
    if "payload" not in row:
        raise _Bad("`payload` is missing")
    line = row.get("line")
    if line is not None and (type(line) is not int or line < 1):
        raise _Bad(f"`line` must be a number from 1, not {line!r}")
    try:
        json.dumps(row, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        raise _Bad(f"chunk `{row['anchor']!a}` holds text that isn't valid Unicode") from None
    return Chunk(path, row["anchor"], row["embed"], row["payload"], line, hash_text(row["embed"]))


def _parse(output: bytes, paths: set[str]) -> tuple[dict[str, list[Chunk]], dict[str, str]]:
    chunks: dict[str, list[Chunk]] = {}
    failed: dict[str, str] = {}
    try:
        lines = output.decode().split("\n")
    except UnicodeDecodeError:
        raise _Bad("the output isn't UTF-8") from None
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, parse_constant=_no_constant)
        except ValueError as e:
            raise _Bad(f"output line {number} is not valid JSON ({e}): {line[:80]}") from None
        result = _chunk(row, paths)
        if isinstance(result, tuple):
            failed[result[0]] = result[1]
        else:
            chunks.setdefault(result.path, []).append(result)
    for path, found in chunks.items():
        _check_anchors(path, found)
    return {p: c for p, c in chunks.items() if p not in failed}, failed


def _check_anchors(path: str, chunks: list[Chunk]) -> None:
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.anchor in seen:
            raise _Bad(f"the anchor `{chunk.anchor}` appears twice in {path}")
        seen.add(chunk.anchor)


def _run(script: Path, files: dict[str, str], timeout: float) -> tuple[dict[str, list[Chunk]], dict[str, str]]:
    rows = "".join(json.dumps({"path": p, "content": c}) + "\n" for p, c in files.items())
    # Fewer surprises, not a sandbox: no keys, no other packages or project files, stable hashes.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON") and not k.endswith("_API_KEY")}
    env |= {"PYTHONHASHSEED": "0", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    with tempfile.TemporaryDirectory(prefix="shiori-") as empty:
        try:
            done = subprocess.run(
                [sys.executable, "-P", "-s", "-S", str(script)],
                input=rows.encode(),
                capture_output=True,
                cwd=empty,
                env=env,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise _Bad(f"took more than {timeout:g} seconds") from None
    if done.returncode:
        lines = done.stderr.decode(errors="replace").strip().splitlines()
        raise _Bad("; ".join(lines[-1:]) or f"ended with exit code {done.returncode}")
    return _parse(done.stdout, set(files))


def _run_script(name: str, script: Path, files: dict[str, str]) -> tuple[dict[str, list[Chunk]], dict[str, str]]:
    try:
        return _run(script, files, TIMEOUT)
    except _Bad as e:
        problem = str(e)
    if len(files) > 1:
        culprits = _culprits(script, files)
        if not culprits:
            raise ChunkerError(
                f"The chunker {name} fails on all files together, but not on any of them alone: {problem}",
                "Let it handle its input one at a time, line by line, without keeping anything between files.",
            )
    else:
        culprits = [(next(iter(files)), problem)]
    listing = "".join(f"\n  {path}: {problem}" for path, problem in culprits)
    raise ChunkerError(
        f"The chunker {name} failed on:{listing}",
        f"Correct {SHIORI}/chunkers/{name}, then check it with `shiori chunk {culprits[0][0]}`. "
        'For a file that can\'t be used, let it print {"path": "…", "error": "…"}.',
    )


def _culprits(script: Path, files: dict[str, str]) -> list[tuple[str, str]]:
    """Run the files one by one, a few at once, until some culprits are known."""

    def alone(item: tuple[str, str]) -> tuple[str, str] | None:
        try:
            _run(script, dict([item]), min(ONE_FILE_TIMEOUT, TIMEOUT))
        except _Bad as e:
            return item[0], str(e)
        return None

    workers, items = min(8, os.cpu_count() or 1), list(files.items())
    found: list[tuple[str, str]] = []
    with ThreadPoolExecutor(workers) as pool:
        for i in range(0, len(items), workers):
            found += [c for c in pool.map(alone, items[i : i + workers]) if c]
            if len(found) >= CULPRITS:
                break
    return found


def _run_builtin(source: Source, files: dict[str, str]) -> dict[str, list[Chunk]]:
    run = BUILTIN[source.chunker].run
    result = {}
    for path, content in files.items():
        rows = run(content, **source.options)
        chunks = [Chunk(path, r["anchor"], r["embed"], r["payload"], r["line"], hash_text(r["embed"])) for r in rows]
        if chunks:
            result[path] = chunks
    return result


def collect(config: Config, paths: list[str], execute: bool = True) -> Collected:
    """Chunk every path that a source covers. Raises ChunkerError when a script fails as a whole."""
    result = Collected()
    matched = [0] * len(config.sources)
    contents: list[dict[str, str]] = [{} for _ in config.sources]
    binary = []
    for path in paths:
        index = next((i for i, s in enumerate(config.sources) if s.matches(path)), None)
        if index is None:
            continue
        matched[index] += 1
        try:
            path.encode()
        except UnicodeEncodeError:
            result.failed[path] = "its name isn't valid UTF-8"
            continue
        if config.sources[index].is_script and not execute:
            result.skipped.append(path)
            continue
        try:
            content = read_text(config.root / path)
        except (Unreadable, OSError) as e:
            result.failed[path] = str(e)
            continue
        if content is None:
            binary.append(path)
        else:
            contents[index][path] = content
    for source, count in zip(config.sources, matched, strict=True):
        if not count:
            patterns = ", ".join(g.pattern for g in source.paths)
            result.notices.append(f"No file matches the source `{patterns}`.")
    if binary:
        result.notices.append(f"Binary files are not indexed: {shorten(binary)}.")
    if result.skipped:
        result.notices.append(f"--no-exec: {len(result.skipped)} files with a chunker script were left alone.")

    for source, files in zip(config.sources, contents, strict=True):
        if not files:
            continue
        if source.is_script:
            script = config.dir / "chunkers" / source.chunker
            chunks, failed = _run_script(source.chunker, script, files)
            result.failed |= failed
        else:
            chunks = _run_builtin(source, files)
        result.chunks |= chunks

    limit = config.model.max_tokens
    for path, chunks in list(result.chunks.items()):
        for chunk in chunks:
            if (size := estimate_tokens(chunk.embed)) > limit:
                result.failed[path] = (
                    f"the `embed` text of chunk `{chunk.anchor}` has about {size} tokens, "
                    f"{config.model.id} takes at most {limit}"
                )
                del result.chunks[path]
                break
    result.chunks = dict(sorted(result.chunks.items()))
    return result


def shorten(items: list[str], limit: int = 5) -> str:
    more = len(items) - limit
    return ", ".join(items[:limit]) + (f" and {more} more" if more > 0 else "")


# --- chunkers.lock ------------------------------------------------------------


def read_lock(config: Config) -> dict[str, str]:
    """Tolerant of merge conflicts: the file is only a record, `sync` writes it anew."""
    try:
        lines = (config.dir / "chunkers.lock").read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return {}
    entries = (line.split() for line in lines if not line.startswith(("<<<<<<<", "=======", ">>>>>>>", "|||||||")))
    return {e[0]: e[1] for e in entries if len(e) == 2}


def current_lock(config: Config, execute: bool = True) -> dict[str, str]:
    """The chunkers in use. Without execution, scripts keep their old entry: their output is unknown."""
    old = {} if execute else read_lock(config)
    lock = {}
    for source in config.sources:
        name = source.chunker
        if not source.is_script:
            lock[name] = BUILTIN[name].version
        elif execute:
            code = (config.dir / "chunkers" / name).read_bytes().replace(b"\r\n", b"\n")
            lock[name] = "sha256:" + hashlib.sha256(code).hexdigest()
        elif name in old:
            lock[name] = old[name]
    return dict(sorted(lock.items()))


def format_lock(lock: dict[str, str]) -> str:
    return "".join(f"{name} {version}\n" for name, version in lock.items())
