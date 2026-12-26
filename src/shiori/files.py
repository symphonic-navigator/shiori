"""Finding files: the repository's root, patterns, and what Git doesn't ignore."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .errors import ShioriError

SHIORI = ".shiori"


def find_root(start: Path) -> Path:
    """The nearest directory with a Shiori configuration, no further up than the Git repository."""
    for directory in [start, *start.parents]:
        if (directory / SHIORI / "config.toml").is_file():
            return directory
        if (directory / ".git").exists():
            break
    raise ShioriError(
        f"No {SHIORI}/config.toml in {start} or above it.",
        "Run `shiori init` in the repository, or read `shiori --agent-help setup`.",
    )


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise ShioriError("Git isn't installed.", "Install Git; Shiori works on Git repositories.") from None


def list_files(root: Path) -> list[str]:
    """Tracked and untracked regular files below root that Git doesn't ignore, sorted."""
    done = run_git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if done.returncode:
        reason = done.stderr.decode(errors="replace").strip()
        raise ShioriError(
            f"Git can't list the files of {root}: {reason}", "Run Shiori inside a Git repository (`git init`)."
        )
    names = {os.fsdecode(n) for n in done.stdout.split(b"\0") if n}
    return sorted(
        n for n in names if SHIORI not in n.split("/") and not (path := root / n).is_symlink() and path.is_file()
    )


def is_ignored(root: Path, path: str) -> bool:
    return run_git(root, "check-ignore", "-q", "--", path).returncode == 0


class Glob:
    """`*` and `?` stay within a directory, `**` crosses directories."""

    def __init__(self, pattern: str):
        self.pattern = pattern
        out, i = "", 0
        while i < len(pattern):
            if pattern.startswith("**/", i) and (i == 0 or pattern[i - 1] == "/"):
                out, i = out + "(?:.*/)?", i + 3
            elif pattern.startswith("**", i):
                out, i = out + ".*", i + 2
            elif pattern[i] == "*":
                out, i = out + "[^/]*", i + 1
            elif pattern[i] == "?":
                out, i = out + "[^/]", i + 1
            elif pattern[i] == "[" and (end := pattern.find("]", i + 2)) > 0:
                body = pattern[i + 1 : end].replace("\\", "\\\\").replace("[", "\\[")
                out += "(?!/)[" + ("^" + body[1:] if body[0] == "!" else body.replace("^", "\\^")) + "]"
                i = end + 1
            else:
                out, i = out + re.escape(pattern[i]), i + 1
        self._regex = re.compile(out, re.DOTALL)

    def matches(self, path: str) -> bool:
        return self._regex.fullmatch(path) is not None


class Unreadable(Exception):
    """A file matches a source, but isn't UTF-8 text."""


def read_text(path: Path) -> str | None:
    """The file as chunkers get it: UTF-8, line endings as LF. None for a binary file."""
    data = path.read_bytes()
    if b"\0" in data:
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise Unreadable(f"not valid UTF-8 (byte {e.start})") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")
