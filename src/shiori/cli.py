"""The command line."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .chunking import collect, shorten
from .config import load
from .errors import CHUNKER, USAGE, ShioriError
from .files import find_root, list_files
from .models import estimate_tokens
from .output import cut, indent, note, payload_text, print_json
from .setup import EXAMPLES, PRIVACY, init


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


def cmd_sync(args: argparse.Namespace) -> int:
    root = find_root(Path.cwd())
    config = load(root)
    collected = collect(config, list_files(root), not args.no_exec)
    note(shorten(collected.notices))
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="shiori",
        description="Semantic search over chosen parts of a Git repository.",
        epilog="Agents: run `shiori --agent-help`. "
        "Exit codes: 0 success, 1 a check or evaluation failed, 2 wrong usage or configuration, "
        "3 provider unreachable or refused, 4 a chunker failed.",
    )
    top.add_argument("--version", action="version", version=f"shiori {__version__}")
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

    p = command("chunk", cmd_chunk, "Show what a chunker makes of a file, without embedding.", json=True)
    p.add_argument("file")
    p.add_argument("--full", action="store_true", help="don't cut long payloads")
    return top


def main(argv: list[str] | None = None) -> int:
    top = parser()
    try:
        args = top.parse_args(argv)
    except SystemExit as e:  # --help, --version, wrong usage
        return int(e.code or 0)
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
    except KeyboardInterrupt:
        return 130
