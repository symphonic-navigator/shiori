"""The built-in chunkers. Raise a chunker's version whenever its output changes."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

CHARS_PER_TOKEN = 4

# Where a piece may end, best first.
_BREAKS = [re.compile(p) for p in (r"\n[ \t]*\n+", r"\n", r"[.!?…。！？]['\")\]]*\s+", r"\s+")]


def _end(content: str, start: int, limit: int) -> int:
    """Where to cut the piece that begins at start: at a paragraph end if possible, else ever smaller."""
    if len(content) - start <= limit:
        return len(content)
    for pattern in _BREAKS:
        ends = [m.end() for m in pattern.finditer(content, start + limit // 2, start + limit)]
        if ends:
            return ends[-1]
    return start + limit


def text(content: str, size: int, pre_roll: int, post_roll: int) -> Iterator[dict[str, Any]]:
    """Pieces of about `size` tokens. The rolls are embedded with a piece but not returned."""
    start, number = 0, 0
    while start < len(content):
        end = _end(content, start, size * CHARS_PER_TOKEN)
        core = content[start:end]
        if core.strip():
            number += 1
            before = content[max(0, start - pre_roll * CHARS_PER_TOKEN) : start]
            if len(before) < start:
                before = before.partition(" ")[2]
            after = content[end : end + post_roll * CHARS_PER_TOKEN]
            if end + len(after) < len(content):
                after = after.rpartition(" ")[0]
            yield {
                "anchor": str(number),
                "embed": (before + core + after).strip(),
                "payload": core.strip(),
                "line": content.count("\n", 0, start + len(core) - len(core.lstrip())) + 1,
            }
        start = end


_HEADING = re.compile(r"(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


def markdown(content: str, size: int, pre_roll: int, post_roll: int) -> Iterator[dict[str, Any]]:
    """Sections by `#` headings, long ones cut like `text`. The heading path is embedded with each piece."""
    sections: list[tuple[list[str], int, list[str]]] = [([], 0, [])]  # path, line index, lines
    levels: list[tuple[int, str]] = []
    fence = ""
    for i, line in enumerate(content.split("\n")):
        if m := _FENCE.match(line):
            if not fence:
                fence = m[1]
            elif m[1].startswith(fence) and not line.strip().strip(fence[0]):
                fence = ""
        elif not fence and (m := _HEADING.fullmatch(line)):
            levels = [x for x in levels if x[0] < len(m[1])] + [(len(m[1]), m[2] or "")]
            sections.append(([title for _, title in levels], i, []))
            continue
        sections[-1][2].append(line)

    used: set[str] = set()

    def unique(anchor: str) -> str:
        candidate, n = anchor, 1
        while candidate in used:
            n += 1
            candidate = f"{anchor} ({n})"
        used.add(candidate)
        return candidate

    for index, (path, line, lines) in enumerate(sections):
        titles = [t for t in path if t]
        name, prefix = "/".join(titles) or "(top)", " > ".join(titles)
        pieces = list(text("\n".join(lines), size, pre_roll, post_roll))
        if not pieces:
            following = sections[index + 1][0] if index + 1 < len(sections) else []
            if titles and following[: len(path)] != path:
                yield {"anchor": unique(name), "embed": prefix, "payload": titles[-1], "line": line + 1}
            continue
        if len(pieces) == 1:
            pieces[0]["anchor"] = unique(name)
        else:
            base = unique(name)
            for piece in pieces:
                piece["anchor"] = unique(f"{base}#{piece['anchor']}")
        for n, piece in enumerate(pieces):
            if prefix:
                piece["embed"] = f"{prefix}\n\n{piece['embed']}"
                piece["line"] = line + 1 if n == 0 else line + 1 + piece["line"]
            yield piece


@dataclass(frozen=True)
class Builtin:
    version: str
    run: Callable[..., Iterator[dict[str, Any]]]
    defaults: dict[str, int] = field(default_factory=lambda: {"size": 400, "pre_roll": 50, "post_roll": 50})


BUILTIN = {"builtin:markdown": Builtin("1", markdown), "builtin:text": Builtin("1", text)}
