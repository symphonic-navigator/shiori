"""The query cache: the vectors of questions, one file per question."""

from __future__ import annotations

import datetime
import hashlib
import unicodedata
from dataclasses import dataclass
from typing import Any

from .cache import Cache
from .config import Config
from .encoding import valid
from .files import SHIORI
from .store import FORMAT, check_inside, dump, objects, replace_file


def normalise(question: str) -> str:
    """Unicode NFC, trimmed and collapsed whitespace, lower case. This is also what gets embedded."""
    return unicodedata.normalize("NFC", " ".join(question.split()).lower())


def name_of(config: Config, question: str) -> str:
    key = "\0".join([config.space, config.instruction, normalise(question)])
    return hashlib.sha256(key.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Query:
    space: str
    question: str
    date: str
    provider: str
    vector: str

    def dump(self) -> bytes:
        return dump(
            {
                "format": FORMAT,
                "space": self.space,
                "question": self.question,
                "date": self.date,
                "provider": self.provider,
                "vector": self.vector,
            }
        )


def _parse(data: dict[str, Any]) -> Query | None:
    fields = [data.get(k) for k in ("space", "question", "date", "provider", "vector")]
    return Query(*fields) if all(isinstance(f, str) for f in fields) else None


def _read(raw: bytes, what: str) -> Query | None:
    """After a merge of the same new question, both sides are complete: take the older one."""
    found = [q for q in map(_parse, objects(raw, what)) if q]
    return min(found, key=lambda q: (q.date, q.vector)) if found else None


def lookup(config: Config, question: str) -> str | None:
    """The vector of a question that was asked before."""
    if not config.cache_queries:
        return None
    name = name_of(config, question)
    path = config.dir / "queries" / f"{name}.json"
    if path.is_file() and not path.is_symlink():
        query = _read(path.read_bytes(), f"{SHIORI}/queries/{name}.json")
        if query and query.space == config.space and valid(query.vector, config.dimensions):
            return query.vector
    local = Cache(config).query(name)
    return local[0] if local and valid(local[0], config.dimensions) else None


def remember(config: Config, question: str, provider: str, vector: str) -> None:
    if not config.cache_queries:
        return
    name, text = name_of(config, question), normalise(question)
    # Only the day: parallel clones asking the same thing then often write the same file.
    date = datetime.datetime.now(datetime.UTC).date().isoformat()
    if config.commit_queries:
        path = config.dir / "queries" / f"{name}.json"
        replace_file(config, path, Query(config.space, text, date, provider, vector).dump())
    else:
        Cache(config).add_query((name, text, date, provider, vector), config.query_limit)


def upkeep(config: Config) -> tuple[dict[str, bytes], list[str]]:
    """Files to write anew after a merge, and files to remove: damaged, of another space, or above the limit."""
    write: dict[str, bytes] = {}
    remove: list[str] = []
    good: list[tuple[str, str]] = []
    for path in sorted((config.dir / "queries").glob("*.json")):
        raw = b"" if path.is_symlink() else path.read_bytes()
        query = _read(raw, f"{SHIORI}/queries/{path.name}")
        if not query or query.space != config.space or not valid(query.vector, config.dimensions):
            remove.append(path.name)
            continue
        good.append((query.date, path.name))
        if (canonical := query.dump()) != raw:
            write[path.name] = canonical
    for _, name in sorted(good)[: max(0, len(good) - config.query_limit)]:
        remove.append(name)
        write.pop(name, None)
    return write, sorted(remove)


def apply_upkeep(config: Config, write: dict[str, bytes], remove: list[str]) -> None:
    for name, data in write.items():
        replace_file(config, config.dir / "queries" / name, data)
    for name in remove:
        path = config.dir / "queries" / name
        check_inside(config, path)
        path.unlink(missing_ok=True)
