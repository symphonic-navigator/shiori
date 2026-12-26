"""`shiori eval`: do the questions in `.shiori/eval.toml` find what they should?"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from dataclasses import dataclass

from .chunking import collect
from .config import Config
from .errors import ProviderError, ShioriError
from .files import SHIORI, list_files
from .search import Connection, Hit, build_index, by_words, question_vector, require_space

FILE = f"{SHIORI}/eval.toml"
EXAMPLE = '[[question]] with `ask = "…"` and `expect = "path"` or `"path#anchor"`'


@dataclass(frozen=True)
class Question:
    ask: str
    expect: tuple[str, ...]


@dataclass(frozen=True)
class Row:
    question: Question
    meaning: int | None  # rank of the first expected hit, from 1
    words: int | None


@dataclass(frozen=True)
class Evaluation:
    top: int
    minimum: int  # how many questions must be found; all, unless eval.toml accepts some misses
    rows: list[Row]
    notices: list[str]

    def found(self, kind: str) -> int:
        return sum((rank := getattr(r, kind)) is not None and rank <= self.top for r in self.rows)

    def first(self, kind: str) -> int:
        return sum(getattr(r, kind) == 1 for r in self.rows)


def read_questions(config: Config) -> tuple[int, int, list[Question]]:
    def fail(message: str) -> ShioriError:
        return ShioriError(f"{FILE}: {message}", f"Write {EXAMPLE}.")

    try:
        data = tomllib.loads((config.dir / "eval.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ShioriError(f"{FILE} doesn't exist.", f"Create it with a few questions: {EXAMPLE}.") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise fail(f"not valid TOML: {e}") from None
    top = data.pop("top", 5)
    if type(top) is not int or top < 1:
        raise fail("`top` must be a number from 1.")
    minimum = data.pop("minimum", None)
    tables = data.pop("question", None)
    if data:
        raise fail(f"unknown key `{min(data)}`. Known: top, minimum, question.")
    if not isinstance(tables, list) or not tables:
        raise fail("there is no [[question]].")
    questions = []
    for number, table in enumerate(tables, 1):
        ask, expect = table.get("ask"), table.get("expect")
        expect = [expect] if isinstance(expect, str) else expect
        if not isinstance(ask, str) or not ask.strip():
            raise fail(f"question {number} needs `ask`.")
        if not isinstance(expect, list) or not expect or not all(isinstance(e, str) for e in expect):
            raise fail(f"question {number} needs `expect`.")
        questions.append(Question(ask, tuple(expect)))
    if minimum is None:
        minimum = len(questions)
    if type(minimum) is not int or not 0 <= minimum <= len(questions):
        raise fail(f"`minimum` must be a number from 0 to the {len(questions)} questions there are.")
    return top, minimum, questions


def _rank(hits: list[Hit], expect: tuple[str, ...]) -> int | None:
    for number, hit in enumerate(hits, 1):
        if hit.chunk.path in expect or f"{hit.chunk.path}#{hit.chunk.anchor}" in expect:
            return number
    return None


def evaluate(config: Config, execute: bool = True, progress: Callable[[str], None] = lambda m: None) -> Evaluation:
    top, minimum, questions = read_questions(config)
    space = require_space(config)
    collected = collect(config, list_files(config.root), execute)
    places = {place for path, row in collected.chunks.items() for c in row for place in (path, f"{path}#{c.anchor}")}
    for question in questions:
        for place in question.expect:
            if place not in places:
                raise ShioriError(f"{FILE}: nothing is indexed at `{place}`.", "Correct `expect`: path or path#anchor.")
    rows = []
    with Connection(config, space) as connection:
        index = build_index(config, connection, collected, progress)
        if index.notices:
            raise ProviderError(index.notices[0], "Run `shiori sync` when the provider answers again.")
        for question in questions:
            meaning = index.rank(question_vector(config, connection, question.ask))
            rows.append(
                Row(
                    question, _rank(meaning, question.expect), _rank(by_words(collected, question.ask), question.expect)
                )
            )
    return Evaluation(top, minimum, rows, collected.notices)
