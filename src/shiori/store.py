"""Reading and writing the committed JSON files, also in the middle of a merge."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import UPGRADE, Config
from .encoding import valid
from .errors import ShioriError
from .files import SHIORI

FORMAT = 1


@dataclass(frozen=True)
class Entry:
    anchor: str
    hash: str
    provider: str
    vector: str


@dataclass
class Shard:
    raw: bytes
    entries: list[Entry]  # only what is usable in the current vector space


def dump(data: Any) -> bytes:
    """Deterministic: key order as given, two spaces, LF, final newline."""
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def sides(text: str) -> list[str]:
    """Our and their version of a file with conflict markers, or the text itself."""
    ours: list[str] = []
    theirs: list[str] = []
    state = "both"
    for line in text.split("\n"):
        marker = line.rstrip("\r")
        if marker.startswith("<<<<<<<"):
            state = "ours"
        elif marker.startswith("|||||||") and state == "ours":
            state = "base"
        elif marker == "=======" and state in ("ours", "base"):
            state = "theirs"
        elif marker.startswith(">>>>>>>") and state == "theirs":
            state = "both"
        else:
            if state in ("both", "ours"):
                ours.append(line)
            if state in ("both", "theirs"):
                theirs.append(line)
    return [text] if len(ours) == len(theirs) == text.count("\n") + 1 else ["\n".join(ours), "\n".join(theirs)]


def objects(raw: bytes, what: str) -> list[dict[str, Any]]:
    """The JSON object in a file, or in each side of its conflict. Refuses newer formats."""
    found = []
    for side in sides(raw.decode("utf-8", "replace")):
        try:
            data = json.loads(side)
        except ValueError:
            continue
        if isinstance(data, dict):
            check_format(data.get("format"), what)
            found.append(data)
    return found


def check_format(version: Any, what: str) -> None:
    if type(version) is int and version > FORMAT:
        raise ShioriError(f"{what} has format {version}, newer than this Shiori understands ({FORMAT}).", UPGRADE)


def replace_file(config: Config, path: Path, data: bytes) -> None:
    """Write through a temporary file and a rename. The temporary file stays out of Git's sight."""
    check_inside(config, path)
    cache = config.dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=cache, prefix="write-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
        os.chmod(name, 0o644)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def check_inside(config: Config, path: Path) -> None:
    for parent in path.relative_to(config.dir).parents:
        if (config.dir / parent).is_symlink():
            raise ShioriError(
                f"{SHIORI}/{parent} is a symlink. Shiori would write outside the repository.",
                "Replace it with a real directory.",
            )


# --- shards -------------------------------------------------------------------

_CHUNK = re.compile(
    r'\{\s*"anchor": ("(?:[^"\\]|\\.)*"),\s*"hash": ("[^"]*"),\s*"provider": ("[^"]*"),\s*"vector": ("[^"]*")\s*\}'
)
_SPACE = re.compile(r'"space": "([^"]*)"')
_HASH = re.compile(r"sha256:[0-9a-f]{64}")


def shard_path(config: Config, source: str) -> Path:
    return config.dir / "vectors" / f"{source}.json"


def format_shard(space: str, entries: list[Entry]) -> bytes:
    chunks = [{"anchor": e.anchor, "hash": e.hash, "provider": e.provider, "vector": e.vector} for e in entries]
    return dump({"format": FORMAT, "space": space, "chunks": chunks})


def _rows(raw: bytes, space: str, what: str) -> list[Any]:
    """The chunk objects of a shard, or whatever is left of them after a merge."""
    text = raw.decode("utf-8", "replace")
    try:
        data = json.loads(text)
    except ValueError:
        rows: list[Any] = []
        for side in sides(text):
            if version := re.search(r'"format": (\d+)', side):
                check_format(int(version[1]), what)
            if (m := _SPACE.search(side)) and m[1] == space:
                for match in _CHUNK.finditer(side):
                    keys = ("anchor", "hash", "provider", "vector")
                    try:
                        rows.append(dict(zip(keys, map(json.loads, match.groups()), strict=True)))
                    except ValueError:
                        continue
        return rows
    if not isinstance(data, dict):
        return []
    check_format(data.get("format"), what)
    chunks = data.get("chunks")
    return chunks if data.get("space") == space and isinstance(chunks, list) else []


def parse_shard(raw: bytes, config: Config, what: str) -> Shard:
    entries = []
    for row in _rows(raw, config.space, what):
        if (
            isinstance(row, dict)
            and all(isinstance(row.get(k), str) for k in ("anchor", "hash", "provider"))
            and _HASH.fullmatch(row["hash"])
            and valid(row.get("vector"), config.dimensions)
        ):
            entries.append(Entry(row["anchor"], row["hash"], row["provider"], row["vector"]))
    return Shard(raw, entries)


def load_shards(config: Config) -> dict[str, Shard]:
    """All shards by the path of their source file."""
    base = config.dir / "vectors"
    shards = {}
    for directory, folders, names in os.walk(base):
        folders.sort()
        for name in sorted(names):
            path = Path(directory, name)
            source = path.relative_to(base).as_posix()
            if not source.endswith(".json"):
                continue
            raw = b"" if path.is_symlink() else path.read_bytes()
            shards[source.removesuffix(".json")] = parse_shard(raw, config, f"{SHIORI}/vectors/{source}")
    return shards


def remove_shard(config: Config, source: str) -> None:
    path = shard_path(config, source)
    check_inside(config, path)
    path.unlink()
    for parent in path.parents:
        if parent == config.dir or any(parent.iterdir()):
            break
        parent.rmdir()
