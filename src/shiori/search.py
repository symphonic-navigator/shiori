"""`shiori search`: by meaning, or by words where no provider answers."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field

from . import queries
from .cache import Cache
from .chunking import Chunk, Collected, collect
from .config import Config
from .errors import ProviderError, ShioriError
from .files import Glob, list_files
from .space import Space, read_space, require_fit, require_same_model
from .sync import embed_missing, plan
from .words import bm25


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


@dataclass
class Result:
    mode: str  # "meaning" or "words"
    hits: list[Hit]
    not_searched: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)


class Connection:
    """A client that is opened only when needed, and checked against the vector space once."""

    def __init__(self, config: Config, space: Space):
        self.config, self.space, self.cache = config, space, Cache(config)
        self._client = None

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, *_: object) -> None:
        if self._client:
            self._client.__exit__()

    @property
    def client(self):
        if not self._client:
            from .providers import Client

            self._client = Client(self.config.model, patient=False)
        return self._client

    def verified(self) -> bool:
        identity = self.client.provider.identity
        return identity in self.space.providers or self.cache.get(self._key(identity)) is not None

    def _key(self, identity: str) -> str:
        return f"verified {self.config.space} {identity}"

    def embed(self, texts: list[str]):
        """Full vectors. The first request to a provider new to this space carries the probes along."""
        probes = [] if self.verified() else [t for t, _ in self.space.probes]
        rows = self.client.embed(texts + probes)
        if probes:
            require_same_model(self.space, rows[len(texts) :], self.client.provider.name)
            self.cache.set(self._key(self.client.provider.identity), "yes")
        return rows[: len(texts)]


def question_vector(config: Config, connection: Connection, question: str) -> str:
    known = queries.lookup(config, question)
    if known:
        return known
    from .vectors import encode, shorten

    text = config.model.query(config.instruction, queries.normalise(question))
    vector = encode(shorten(connection.embed([text]), config.dimensions))[0]
    with contextlib.suppress(OSError):  # a read-only checkout can still be searched
        queries.remember(config, question, connection.client.provider.name, vector)
    return vector


@dataclass
class Index:
    """The chunks with their vectors, ready to compare with any number of questions."""

    chunks: list[Chunk]
    matrix: object  # one row per chunk
    not_searched: list[str]
    notices: list[str]

    def rank(self, vector: str) -> list[Hit]:
        if not self.chunks:
            return []
        from .vectors import decode

        scores = self.matrix @ decode([vector])[0]
        return rank(self.chunks, scores.tolist())


def rank(chunks: list[Chunk], scores: list[float]) -> list[Hit]:
    order = sorted(range(len(chunks)), key=lambda i: -scores[i])
    return [Hit(chunks[i], scores[i]) for i in order]


def build_index(config: Config, connection: Connection, collected: Collected, progress: Callable[[str], None]) -> Index:
    """Vectors from the shards and the cache. Changed chunks are embedded into the cache, never into shards."""
    from .vectors import decode, shorten

    work = plan(config, collected, connection.cache.vectors(config.space))
    fresh: dict[str, tuple[str, str]] = {}
    notices = []
    if work.missing:
        progress(f"Embedding {len(work.missing)} texts that changed since the last sync.")
        try:
            if not connection.verified():
                connection.embed([])
            fresh = embed_missing(config, connection.client, work.missing, connection.cache)
        except ProviderError as e:
            notices.append(f"Changed content could not be embedded. {e}")
            fresh = {h: v for h, v in connection.cache.vectors(config.space).items() if h in work.missing}
    chunks, vectors, left_out = [], [], set(collected.kept)
    for path, row in work.entries.items():
        for chunk, entry in zip(collected.chunks[path], row, strict=True):
            vector = entry.vector if entry else fresh.get(chunk.hash, ("",))[0]
            if vector:
                chunks.append(chunk)
                vectors.append(vector)
            else:
                left_out.add(path)
    matrix = shorten(decode(vectors), config.dimensions) if vectors else None
    return Index(chunks, matrix, sorted(left_out), notices)


def by_words(collected: Collected, question: str) -> list[Hit]:
    chunks = [c for row in collected.chunks.values() for c in row]
    return [h for h in rank(chunks, bm25(question, [c.embed for c in chunks])) if h.score > 0]


def in_scope(paths: list[str], scope: str | None) -> list[str]:
    if not scope:
        return paths
    scope = scope.removeprefix("./").rstrip("/")
    if scope in ("", "."):
        return paths
    glob = Glob(scope) if any(c in scope for c in "*?[") else None
    return [p for p in paths if p == scope or p.startswith(scope + "/") or (glob and glob.matches(p))]


def require_space(config: Config) -> Space:
    space = read_space(config)
    if not space:
        raise ShioriError(
            "There are no vectors yet.", "Run `shiori sync` first, or search by words with `shiori search --words`."
        )
    require_fit(space, config)
    return space


def search(
    config: Config,
    question: str,
    *,
    top: int = 5,
    scope: str | None = None,
    words: bool = False,
    execute: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> Result:
    if not question.strip():
        raise ShioriError("The question is empty.", 'Ask something, such as `shiori search "ordering a beer"`.')
    space = None if words else require_space(config)
    collected = collect(config, in_scope(list_files(config.root), scope), execute)
    # With a scope, sources outside it have no files; that says nothing about the configuration.
    notices = [] if scope else list(collected.notices)
    if scope and not collected.chunks and not collected.kept:
        notices.append(f"No indexed file lies in {scope}.")

    if space:
        with Connection(config, space) as connection:
            try:
                vector = question_vector(config, connection, question)
            except ProviderError as e:
                notices.insert(0, f"Searched by words only, not by meaning. {e} {e.next_step}")
            else:
                index = build_index(config, connection, collected, progress)
                hits = index.rank(vector)[:top]
                return Result("meaning", hits, index.not_searched, notices + index.notices)
    return Result("words", by_words(collected, question)[:top], sorted(collected.kept), notices)
