"""The command line."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .chunking import collect
from .config import load
from .errors import CHUNKER, FAILED, USAGE, ShioriError
from .files import find_root, list_files
from .models import estimate_tokens
from .output import cut, indent, note, payload_text, print_json
from .setup import EXAMPLES, PRIVACY, agent_help, init


def cmd_init(args: argparse.Namespace) -> int:
    for path in init(Path.cwd(), args.example):
        print(f"created {path}")
    print(f"\n{PRIVACY}\n")
    print("Next: describe your content under [[source]] in .shiori/config.toml, then run `shiori sync`.")
    print("Agents: read `shiori --agent-help setup` first.")
    return 0


def cmd_chunk(args: argparse.Namespace) -> int:
    root = find_root(Path.cwd())
    config = load(root)
    path = Path(os.path.relpath(os.path.abspath(args.file), root)).as_posix()
    source = config.source_of(path)
    if source is None:
        raise ShioriError(f"No [[source]] covers {path}.", "Add one to .shiori/config.toml.")
    if path not in list_files(root):
        raise ShioriError(
            f"{path} is not indexed: it doesn't exist, is a symlink or is ignored by Git.", "Name another file."
        )
    if source.is_script and args.no_exec:
        raise ShioriError(f"{path} needs the script {source.chunker}, which --no-exec forbids.", "Drop --no-exec.")
    collected = collect(config, [path])
    if path in collected.failed:
        raise ShioriError(f"{path}: {collected.failed[path]}", "Correct the file or its chunker.", CHUNKER)
    chunks = collected.chunks.get(path, [])
    if args.json:
        rows = [
            {"anchor": c.anchor, "line": c.line, "embed": c.embed, "payload": c.payload, "hash": c.hash} for c in chunks
        ]
        print_json({"schema": 1, "path": path, "chunker": source.chunker, "chunks": rows})
        return 0
    print(f"{path}: {len(chunks)} chunks from {source.chunker}")
    for c in chunks:
        payload, was_cut = cut(c.payload, args.full)
        print(f"\n{c.anchor}" + (f"  (line {c.line})" if c.line else ""))
        print(f"   embedded, about {estimate_tokens(c.embed)} tokens:")
        print(indent(c.embed, "      "))
        print("   returned:")
        print(indent(payload_text(payload), "      ") + (" … (cut, see --full)" if was_cut else ""))
    return 0


def _confirm(yes: bool):
    def ask(question: str) -> bool:
        if yes:
            return True
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            return False
        print(f"{question} Continue? [y/N] ", end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip().lower() in ("y", "yes")

    return ask


def cmd_sync(args: argparse.Namespace) -> int:
    from .sync import sync

    report = sync(
        load(find_root(Path.cwd())),
        dry_run=args.dry_run,
        rebuild=args.rebuild,
        prune=args.prune,
        execute=not args.no_exec,
        confirm=_confirm(args.yes),
        progress=lambda done, total: note(f"embedded {done} of {total}"),
    )
    for notice in report.notices:
        note(f"note: {notice}")
    for line in report.lines:
        print(line)
    if report.failed:
        note(f"error: {len(report.failed)} files can't be used; the vectors they had were kept:")
        for path, reason in report.failed.items():
            note(f"  {path}: {reason}")
        note("next: correct them or their chunker, or exclude them in .shiori/config.toml.")
        return CHUNKER
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from .sync import check

    problems, report = check(load(find_root(Path.cwd())), not args.no_exec)
    for notice in report.notices:
        note(f"note: {notice}")
    if problems:
        for problem in problems:
            print(problem)
        note(f"error: {len(problems)} problems.\nnext: run `shiori sync` and commit .shiori/.")
        return FAILED
    for line in report.lines:
        print(line)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    from .search import search

    if args.top < 1:
        raise ShioriError("--top must be at least 1.", "Try --top 5.")
    result = search(
        load(find_root(Path.cwd())),
        args.question,
        top=args.top,
        scope=args.path,
        words=args.words,
        execute=not args.no_exec,
        progress=(lambda message: None) if args.json else note,
    )
    hits = [(h, *cut(h.chunk.payload, args.full)) for h in result.hits]
    if args.json:
        print_json(
            {
                "schema": 1,
                "question": args.question,
                "mode": result.mode,
                "hits": [
                    {
                        "path": h.chunk.path,
                        "anchor": h.chunk.anchor,
                        "line": h.chunk.line,
                        "score": round(h.score, 4),
                        "payload": payload,
                        "cut": was_cut,
                    }
                    for h, payload, was_cut in hits
                ],
                "not_searched": result.not_searched,
                "notices": result.notices,
            }
        )
        return 0
    for notice in result.notices:
        note(f"note: {notice}")
    if result.not_searched:
        note(f"note: not searched: {', '.join(result.not_searched)}")
    if not hits:
        print("Nothing found.")
    for number, (h, payload, was_cut) in enumerate(hits, 1):
        line = f":{h.chunk.line}" if h.chunk.line else ""
        print(f"{number}. {h.score:.3f}  {h.chunk.path}{line}  {h.chunk.anchor}")
        print(indent(payload_text(payload)) + (" … (cut, see --full)" if was_cut else ""))
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from .evaluate import evaluate

    result = evaluate(load(find_root(Path.cwd())), not args.no_exec, (lambda message: None) if args.json else note)
    total, found = len(result.rows), result.found("meaning")
    if args.json:
        summary = {k: {"found": result.found(k), "first": result.first(k)} for k in ("meaning", "words")}
        rows = [
            {
                "ask": r.question.ask,
                "expect": list(r.question.expect),
                "rank_meaning": r.meaning,
                "rank_words": r.words,
            }
            for r in result.rows
        ]
        print_json(
            {"schema": 1, "top": result.top, "minimum": result.minimum, "total": total, **summary, "questions": rows}
        )
    else:
        for notice in result.notices:
            note(f"note: {notice}")
        print("Rank of the expected hit:\n\nmeaning  words  question")
        for r in result.rows:
            print(f"{r.meaning or '-':>7}  {r.words or '-':>5}  {r.question.ask}")
        print()
        for kind in ("meaning", "words"):
            print(
                f"by {kind + ':':<8} {result.found(kind)} of {total} in the top {result.top}, "
                f"{result.first(kind)} in first place"
            )
    if found < result.minimum:
        note(
            f"error: {found} of {total} questions found their hit in the top {result.top}, needed: {result.minimum}.\n"
            "next: look at the texts with `shiori chunk <file>`; often a summary in plain language is missing."
        )
        return FAILED
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import doctor

    lines, code = doctor(Path.cwd())
    print("\n".join(lines))
    return code


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="shiori",
        description="Semantic search over chosen parts of a Git repository.",
        epilog="Agents: run `shiori --agent-help`. "
        "Exit codes: 0 success, 1 a check or evaluation failed, 2 wrong usage or configuration, "
        "3 provider unreachable or refused, 4 a chunker failed.",
    )
    top.add_argument("--version", action="version", version=f"shiori {__version__}")
    top.add_argument(
        "--agent-help",
        nargs="?",
        const="daily",
        choices=("daily", "setup"),
        metavar="setup",
        help="how agents use Shiori; with `setup`, how they set it up",
    )
    commands = top.add_subparsers(dest="command", metavar="COMMAND")

    def command(name: str, run, help: str, *, executes: bool = True, json: bool = False) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help, description=help)
        sub.set_defaults(run=run)
        if executes:
            sub.add_argument("--no-exec", action="store_true", help="run no chunker scripts, only built-in chunkers")
        if json:
            sub.add_argument("--json", action="store_true", help="print JSON")
        return sub

    p = command("init", cmd_init, "Create .shiori/ with a commented configuration.", executes=False)
    p.add_argument("--example", choices=EXAMPLES, help="add a working chunker and source")

    p = command("sync", cmd_sync, "Bring the vectors in line with the files.")
    p.add_argument("--dry-run", action="store_true", help="show what would happen, change nothing")
    p.add_argument("--rebuild", action="store_true", help="embed everything again, after a change of the model")
    p.add_argument("--yes", action="store_true", help="don't ask before a rebuild")
    p.add_argument("--prune", action="store_true", help="remove orphaned shards even if they are many")

    command("check", cmd_check, "Are all vectors up to date? Needs no network and no key.")

    p = command("search", cmd_search, "Search by meaning.", json=True)
    p.add_argument("question")
    p.add_argument("--top", type=int, default=5, metavar="N", help="how many hits to show (default: 5)")
    p.add_argument("--path", metavar="PATH", help="only below this directory or pattern, from the repository's root")
    p.add_argument("--words", action="store_true", help="search by words instead, without a provider")
    p.add_argument("--full", action="store_true", help="don't cut long payloads")

    command("eval", cmd_eval, "Run the questions in .shiori/eval.toml, compare meaning with words.", json=True)

    p = command("chunk", cmd_chunk, "Show what a chunker makes of a file, without embedding.", json=True)
    p.add_argument("file")
    p.add_argument("--full", action="store_true", help="don't cut long payloads")

    command("doctor", cmd_doctor, "Check configuration, provider, key and vector space.", executes=False)
    return top


def main(argv: list[str] | None = None) -> int:
    top = parser()
    try:
        args = top.parse_args(argv)
    except SystemExit as e:  # --help, --version, wrong usage
        return int(e.code or 0)
    if args.agent_help:
        print(agent_help(args.agent_help), end="")
        return 0
    if not args.command:
        top.print_help()
        return USAGE
    try:
        return args.run(args)
    except ShioriError as e:
        sys.stdout.flush()
        print(f"error: {e}\nnext: {e.next_step}", file=sys.stderr)
        return e.code
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except OSError as e:
        print(f"error: {e}\nnext: check that the file exists and that you may read and write it.", file=sys.stderr)
        return USAGE
    except KeyboardInterrupt:
        return 130
