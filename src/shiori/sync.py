"""`shiori sync` and `shiori check`: hashes decide what is embedded, written and removed."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from threading import Event

from . import queries
from .cache import Cache
from .chunking import Collected, collect, current_lock, format_lock, read_lock, shorten
from .config import Config
from .errors import ShioriError
from .files import SHIORI, is_ignored, list_files
from .models import estimate_tokens
from .space import Space, create, mismatch, read_space, require_fit, require_same_model
from .store import Entry, Shard, format_shard, load_shards, remove_shard, replace_file, shard_path

BATCH_TEXTS = 64
BATCH_TOKENS = 32000
PARALLEL = 4
ORPHAN_SHARE = 0.2  # more orphans than this, and at least ORPHAN_MINIMUM, look like a mistyped pattern
ORPHAN_MINIMUM = 10


@dataclass
class Plan:
    collected: Collected
    shards: dict[str, Shard]
    entries: dict[str, list[Entry | None]]  # per file, None where the vector is missing
    missing: dict[str, str]  # hash: text, in source order
    orphans: list[str]

    @property
    def tokens(self) -> int:
        return sum(map(estimate_tokens, self.missing.values()))

    @property
    def lost(self) -> list[str]:
        """Orphans with content that is found nowhere else. Moved files are not among them."""
        present = {c.hash for chunks in self.collected.chunks.values() for c in chunks}
        return [
            path
            for path in self.orphans
            if not self.shards[path].entries or any(e.hash not in present for e in self.shards[path].entries)
        ]

    def suspicious(self) -> bool:
        lost = len(self.lost)
        return lost >= ORPHAN_MINIMUM and lost > ORPHAN_SHARE * len(self.shards)


def plan(config: Config, collected: Collected, cached: dict[str, tuple[str, str]], reuse: bool = True) -> Plan:
    """Compare the chunks with the shards. A file's own shard wins, then other shards, then the cache."""
    shards = load_shards(config)
    known: dict[str, tuple[str, str]] = {}
    if reuse:
        for shard in shards.values():
            for e in shard.entries:
                known[e.hash] = min(known.get(e.hash, (e.vector, e.provider)), (e.vector, e.provider))
    known = {**cached, **known}

    entries: dict[str, list[Entry | None]] = {}
    missing: dict[str, str] = {}
    for path, chunks in collected.chunks.items():
        own: dict[str, list[Entry]] = {}
        if reuse and path in shards:
            for e in shards[path].entries:
                own.setdefault(e.hash, []).append(e)
        row: list[Entry | None] = []
        for chunk in chunks:
            if mine := own.get(chunk.hash):
                best = min(mine, key=lambda e: (e.anchor != chunk.anchor, e.vector, e.provider))
                row.append(replace(best, anchor=chunk.anchor))
            elif found := known.get(chunk.hash):
                row.append(Entry(chunk.anchor, chunk.hash, found[1], found[0]))
            else:
                row.append(None)
                missing[chunk.hash] = chunk.embed
        entries[path] = row
    orphans = [p for p in shards if p not in collected.chunks and p not in collected.kept]
    return Plan(collected, shards, entries, missing, orphans)


def embed_missing(
    config: Config,
    client,
    missing: dict[str, str],
    cache: Cache,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> dict[str, tuple[str, str]]:
    """Embed the texts, a few batches at once. Finished batches are cached at once, so nothing is paid twice."""
    from .vectors import encode, shorten

    batches: list[list[tuple[str, str]]] = []
    tokens = 0
    for item in missing.items():
        size = estimate_tokens(item[1])
        if not batches or len(batches[-1]) >= BATCH_TEXTS or tokens + size > BATCH_TOKENS:
            batches.append([])
            tokens = 0
        batches[-1].append(item)
        tokens += size

    done: dict[str, tuple[str, str]] = {}
    failure: ShioriError | None = None
    name = client.provider.name
    stop = Event()  # cancelled futures would never come out of as_completed

    def embed(batch: list[tuple[str, str]]):
        return None if stop.is_set() else client.embed([text for _, text in batch])

    with ThreadPoolExecutor(PARALLEL) as pool:
        jobs = {pool.submit(embed, batch): batch for batch in batches}
        try:
            for job in as_completed(jobs):
                try:
                    full = job.result()
                except ShioriError as e:
                    failure = failure or e
                    stop.set()
                    continue
                if full is None:
                    continue
                vectors = encode(shorten(full, config.dimensions))
                hashes = [h for h, _ in jobs[job]]
                cache.add_vectors(config.space, [(h, name, v) for h, v in zip(hashes, vectors, strict=True)])
                done |= {h: (v, name) for h, v in zip(hashes, vectors, strict=True)}
                progress(len(done), len(missing))
        finally:
            stop.set()
    if failure:
        raise type(failure)(
            f"{failure}\n{len(done)} of {len(missing)} texts are embedded and kept in the local cache.",
            failure.next_step + " The next run continues from there.",
        )
    return done


@contextmanager
def _one_at_a_time(config: Config) -> Iterator[None]:
    import fcntl

    path = config.dir / "cache" / "sync.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ShioriError("Another sync is running in this clone.", "Wait for it, then run it again.") from None
        yield


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)


def _script_changes(config: Config, plan: Plan, new: dict[str, str]) -> list[str]:
    """Which chunker changed since the last sync, and how many texts that affects."""
    old, lines = read_lock(config), []
    for name, version in new.items():
        if name not in old or old[name] == version:
            continue
        total = affected = 0
        for path, chunks in plan.collected.chunks.items():
            source = config.source_of(path)
            if source and source.chunker == name:
                before = {e.hash for e in plan.shards[path].entries} if path in plan.shards else set()
                total += len(chunks)
                affected += sum(c.hash not in before for c in chunks)
        lines.append(f"The chunker {name} changed since the last sync: {affected} of {total} texts are affected.")
    return lines


def sync(
    config: Config,
    *,
    dry_run: bool = False,
    rebuild: bool = False,
    prune: bool = False,
    execute: bool = True,
    confirm: Callable[[str], bool] = lambda question: False,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> Report:
    if dry_run:
        return _sync(config, True, rebuild, prune, execute, confirm, progress)
    with _one_at_a_time(config):
        return _sync(config, False, rebuild, prune, execute, confirm, progress)


def _sync(config: Config, dry_run, rebuild, prune, execute, confirm, progress) -> Report:
    from .providers import Client

    cache = Cache(config)
    try:
        space = read_space(config)
    except ShioriError:
        if not rebuild:
            raise
        space = None
    if space and not rebuild:
        require_fit(space, config)
    if rebuild and not execute:
        raise ShioriError("--rebuild needs the chunker scripts, which --no-exec forbids.", "Drop one of them.")

    collected = collect(config, list_files(config.root), execute)
    if rebuild and collected.failed:
        raise ShioriError(
            "A rebuild needs every file, but these can't be used:" + _listing(collected.failed),
            "Correct or exclude them, then run it again.",
        )
    resuming = rebuild and cache.get("rebuild") == config.space
    cached = {} if rebuild and not resuming else cache.vectors(config.space)
    work = plan(config, collected, cached, reuse=not rebuild)
    lock = current_lock(config, execute)
    report = Report(_script_changes(config, work, lock), collected.failed, collected.notices)

    if work.suspicious() and not prune:
        message = (
            f"{len(work.lost)} of {len(work.shards)} shards no longer belong to any file, "
            f"for example {shorten(work.lost, 3)}. That looks like a mistyped pattern in {SHIORI}/config.toml."
        )
        if not dry_run:
            raise ShioriError(message, "Correct the pattern, or run `shiori sync --prune` to remove them.")
        report.notices.append(message + " A real sync would stop here without --prune.")

    write_queries, remove_queries = queries.upkeep(config)
    if dry_run:
        changed = [p for p, row in work.entries.items() if None in row or _shard_differs(config, work, p, row)]
        report.lines.append(
            f"Would embed {len(work.missing)} texts, about {work.tokens} tokens, "
            f"write {len(changed)} shards and remove {len(work.orphans)}."
        )
        return report
    if rebuild:
        question = f"This embeds {len(work.missing)} texts again, about {work.tokens} tokens."
        if not confirm(question):
            raise ShioriError(question, "Run `shiori sync --rebuild --yes` to do it.")
        if not resuming:
            cache.clear_vectors(config.space)
            cache.set("rebuild", config.space)

    fresh: dict[str, tuple[str, str]] = {}
    used = None
    new_space = None if rebuild else space
    if work.missing or (not new_space and work.entries):
        with Client(config.model) as client:
            new_space = _verified(config, client, new_space)
            fresh = embed_missing(config, client, work.missing, cache, progress)
            used = client.provider.name

    written = 0
    for path, row in work.entries.items():
        chunks = collected.chunks[path]
        full = [
            e or Entry(c.anchor, c.hash, fresh[c.hash][1], fresh[c.hash][0]) for e, c in zip(row, chunks, strict=True)
        ]
        if _shard_differs(config, work, path, full):
            replace_file(config, shard_path(config, path), format_shard(config.space, full))
            written += 1
    for path in work.orphans:
        remove_shard(config, path)
    queries.apply_upkeep(config, write_queries, remove_queries)
    other = _write_if_changed(config, "chunkers.lock", format_lock(lock).encode())
    if new_space:
        other |= _write_if_changed(config, "space.json", new_space.dump())
    if rebuild:
        cache.set("rebuild", None)

    total = sum(map(len, work.entries.values()))
    if written or work.orphans or write_queries or remove_queries or other:
        by = f" by {used}" if fresh else ""
        report.lines.append(
            f"{total} chunks in {len(work.entries)} files: {len(work.missing)} embedded{by}, "
            f"{written} shards written, {len(work.orphans)} removed."
        )
        if write_queries or remove_queries:
            report.lines.append(f"Questions: {len(write_queries)} repaired, {len(remove_queries)} removed.")
        report.lines.append(f"Commit {SHIORI}/ together with the content.")
    else:
        report.lines.append(f"Up to date: {total} chunks in {len(work.entries)} files.")
    return report


def _verified(config: Config, client, space: Space | None) -> Space:
    """The space, with this provider among the verified ones."""
    if space is None:
        return create(config, client)
    identity = client.provider.identity
    if identity not in space.providers:
        require_same_model(space, client.embed([t for t, _ in space.probes]), client.provider.name)
        space = space.with_provider(identity)
    return space


def _shard_differs(config: Config, work: Plan, path: str, row: list[Entry | None]) -> bool:
    entries = [e for e in row if e]
    return path not in work.shards or work.shards[path].raw != format_shard(config.space, entries)


def _write_if_changed(config: Config, name: str, data: bytes) -> bool:
    path = config.dir / name
    if path.is_file() and not path.is_symlink() and path.read_bytes() == data:
        return False
    replace_file(config, path, data)
    return True


def _listing(failed: dict[str, str]) -> str:
    return "".join(f"\n  {path}: {reason}" for path, reason in failed.items())


def check(config: Config, execute: bool = True) -> tuple[list[str], Report]:
    """The problems that `sync` would repair, without network and key."""
    collected = collect(config, list_files(config.root), execute)
    report = Report(notices=collected.notices)
    problems = [f"{path}: {reason}" for path, reason in collected.failed.items()]
    if is_ignored(config.root, f"{SHIORI}/vectors/x.json"):
        report.lines.append("Vectors are not committed: Git ignores .shiori/vectors/, so each clone builds its own.")
        return problems, report

    space = read_space(config)
    if space and not space.fits(config):
        return [*problems, mismatch(space, config) + " Run `shiori sync --rebuild`."], report
    if not space and collected.chunks:
        problems.append(f"{SHIORI}/space.json is missing")
    work = plan(config, collected, {})
    for path, row in work.entries.items():
        if missing := row.count(None):
            problems.append(f"{path}: {missing} of {len(row)} chunks without a vector")
        elif _shard_differs(config, work, path, row):
            problems.append(f"{path}: its shard is outdated")
    problems += [f"{path}: its shard is orphaned, no indexed file belongs to it" for path in work.orphans]
    if read_lock(config) != current_lock(config, execute):
        problems.append(f"{SHIORI}/chunkers.lock is outdated: a chunker changed")
    write, _ = queries.upkeep(config)
    problems += [f"{SHIORI}/queries/{name} holds a merge conflict or is not in Shiori's format" for name in write]
    total = sum(map(len, work.entries.values()))
    report.lines.append(f"All vectors are up to date: {total} chunks in {len(work.entries)} files.")
    return problems, report
