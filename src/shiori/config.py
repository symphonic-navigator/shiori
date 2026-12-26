"""`.shiori/config.toml`: what is indexed, with which model and chunkers."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .builtin import BUILTIN
from .errors import ShioriError
from .files import SHIORI, Glob
from .models import MODELS, Model

VERSION = 1
FILE = f"{SHIORI}/config.toml"
DEFAULT_INSTRUCTION = "Given a question about this project, retrieve the passages that answer it"
UPGRADE = "Install a newer Shiori: https://github.com/symphonic-navigator/shiori#install"


@dataclass(frozen=True)
class Source:
    paths: tuple[Glob, ...]
    exclude: tuple[Glob, ...]
    chunker: str
    options: dict[str, int] = field(default_factory=dict)

    @property
    def is_script(self) -> bool:
        return not self.chunker.startswith("builtin:")

    def matches(self, path: str) -> bool:
        return any(g.matches(path) for g in self.paths) and not any(g.matches(path) for g in self.exclude)


@dataclass(frozen=True)
class Config:
    root: Path
    model: Model
    dimensions: int
    instruction: str
    sources: tuple[Source, ...]
    cache_queries: bool
    commit_queries: bool
    query_limit: int

    @property
    def space(self) -> str:
        return f"{self.model.id}/{self.dimensions}"

    @property
    def dir(self) -> Path:
        return self.root / SHIORI

    def source_of(self, path: str) -> Source | None:
        return next((s for s in self.sources if s.matches(path)), None)


def _fail(message: str, next_step: str = f"Correct {FILE}.") -> ShioriError:
    return ShioriError(f"{FILE}: {message}", next_step)


def _take(table: Any, where: str, known: dict[str, tuple[type, Any]]) -> dict[str, Any]:
    """The table's values with defaults, or an error that names the wrong key."""
    if not isinstance(table, dict):
        raise _fail(f"{where} must be a table.")
    for key in table:
        if key not in known:
            raise _fail(f"unknown key `{key}` in {where}. Known: {', '.join(sorted(known))}.")
    values = {}
    for key, (kind, default) in known.items():
        value = table.get(key, default)
        if type(value) is not kind:
            raise _fail(f"`{key}` in {where} must be of type {kind.__name__}, not {value!r}.")
        values[key] = value
    return values


def _patterns(values: list[Any], where: str) -> tuple[Glob, ...]:
    for value in values:
        if not isinstance(value, str) or not value:
            raise _fail(f'{where} must hold patterns such as "docs/**/*.md", not {value!r}.')
        if value.startswith(("/", "~")) or "\\" in value or ".." in value.split("/"):
            raise _fail(
                f"the pattern `{value}` leads outside the repository.",
                f"Write patterns relative to the directory that holds {SHIORI}/, with `/` between directories.",
            )
    return tuple(Glob(v.removeprefix("./")) for v in values)


def _chunker(root: Path, name: str) -> None:
    if name in BUILTIN:
        return
    rule = f"Use a Python file directly in {SHIORI}/chunkers/, or one of: {', '.join(sorted(BUILTIN))}."
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.py", name):
        raise _fail(f"the chunker `{name}` is not allowed.", rule)
    path = root / SHIORI / "chunkers" / name
    if path.is_symlink():
        raise _fail(f"the chunker `{name}` is a symlink, which is not allowed.", rule)
    if not path.is_file():
        raise _fail(f"the chunker `{name}` doesn't exist.", f"Create {SHIORI}/chunkers/{name}. {rule}")


def _source(root: Path, table: Any, number: int) -> Source:
    where = f"[[source]] number {number}"
    chunker = table.get("chunker") if isinstance(table, dict) else None
    sizes = BUILTIN[chunker].defaults if chunker in BUILTIN else {}
    if chunker not in BUILTIN and isinstance(table, dict):
        for key in ("size", "pre_roll", "post_roll"):
            if key in table:
                raise _fail(f"`{key}` in {where} works only with built-in chunkers: {', '.join(BUILTIN)}.")
    known: dict[str, tuple[type, Any]] = {"paths": (list, None), "exclude": (list, []), "chunker": (str, None)}
    known |= {k: (int, v) for k, v in {"size": 400, "pre_roll": 50, "post_roll": 50, **sizes}.items()}
    values = _take(table, where, known)
    if not values["paths"]:
        raise _fail(f"`paths` in {where} is empty.")
    _chunker(root, values["chunker"])
    options = {k: values[k] for k in sizes}
    if options and (options["size"] < 1 or options["pre_roll"] < 0 or options["post_roll"] < 0):
        raise _fail(f"`size` in {where} must be at least 1, `pre_roll` and `post_roll` at least 0.")
    return Source(
        _patterns(values["paths"], f"`paths` in {where}"),
        _patterns(values["exclude"], f"`exclude` in {where}"),
        values["chunker"],
        options,
    )


def load(root: Path) -> Config:
    base = root / SHIORI
    for path in [base, *(base / n for n in ("chunkers", "vectors", "queries", "cache"))]:
        if path.is_symlink():
            raise ShioriError(
                f"{path.relative_to(root)} is a symlink. Shiori would read or write outside the repository.",
                "Replace it with a real directory.",
            )
    try:
        data = tomllib.loads((base / "config.toml").read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise _fail(f"not valid TOML: {e}") from None

    version = data.pop("version", None)
    if type(version) is not int:
        raise _fail(f"`version` is missing. The current one is {VERSION}.", f"Add `version = {VERSION}`.")
    if version > VERSION:
        raise _fail(f"version {version} is newer than this Shiori understands ({VERSION}).", UPGRADE)
    for key in ("provider", "providers", "url"):
        if key in data:
            raise _fail(
                f"`{key}` can't be set in a repository: the provider is each user's own choice.",
                "Remove it, and set SHIORI_PROVIDER or ~/.config/shiori/config.toml.",
            )
    top = _take(data, "the file", {"model": (dict, {}), "query_cache": (dict, {}), "source": (list, [])})

    model_id = top["model"].get("id", "qwen3-embedding-8b")
    if model_id not in MODELS:
        raise _fail(f"unknown model `{model_id}`. Known: {', '.join(MODELS)}.")
    model = MODELS[model_id]
    settings = _take(
        top["model"],
        "[model]",
        {
            "id": (str, model.id),
            "dimensions": (int, model.default_dimensions),
            "query_instruction": (str, DEFAULT_INSTRUCTION),
        },
    )
    if not 1 <= settings["dimensions"] <= model.dimensions:
        raise _fail(f"`dimensions` of {model.id} must be between 1 and {model.dimensions}.")
    queries = _take(
        top["query_cache"], "[query_cache]", {"enabled": (bool, True), "commit": (bool, True), "limit": (int, 500)}
    )
    if queries["limit"] < 0:
        raise _fail("`limit` in [query_cache] must be at least 0.")
    if not top["source"]:
        raise _fail("there is no [[source]], so there is nothing to index.", f"Add a [[source]] to {FILE}.")
    return Config(
        root=root,
        model=model,
        dimensions=settings["dimensions"],
        instruction=settings["query_instruction"],
        sources=tuple(_source(root, t, i) for i, t in enumerate(top["source"], 1)),
        cache_queries=queries["enabled"],
        commit_queries=queries["commit"],
        query_limit=queries["limit"],
    )
