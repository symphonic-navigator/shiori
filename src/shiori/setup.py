"""`shiori init`: create `.shiori/`."""

from __future__ import annotations

from importlib import resources
from pathlib import Path

from .errors import ShioriError
from .files import SHIORI, run_git

PRIVACY = (
    "Shiori stores search questions in plain text in `.shiori/queries/` and commits them by default. "
    "Everyone who can read the repository can read them, and they stay in Git's history. "
    "Set `commit = false` or `enabled = false` under `[query_cache]` to change this. "
    "Indexed texts and questions are sent to your embedding provider."
)

EXAMPLES = ("quest-json",)

GITATTRIBUTES = """\
vectors/** text eol=lf -diff linguist-generated=true
queries/** text eol=lf -diff linguist-generated=true
"""


def template(name: str) -> str:
    return (resources.files("shiori") / "templates" / name).read_text(encoding="utf-8")


def init(directory: Path, example: str | None) -> list[str]:
    """Create the files and return their paths."""
    done = run_git(directory, "rev-parse", "--is-inside-work-tree")
    if done.stdout.strip() != b"true":
        raise ShioriError(f"{directory} is not in a Git repository.", "Run `git init` first, or change directory.")
    base = directory / SHIORI
    if (base / "config.toml").exists():
        raise ShioriError(f"{base / 'config.toml'} already exists.", "Edit it, or continue with `shiori sync`.")
    if base.is_symlink():
        raise ShioriError(f"{base} is a symlink.", "Replace it with a real directory.")
    files = {
        "config.toml": template("config.toml").replace("#SOURCES#\n", template(f"sources-{example or 'none'}.toml")),
        ".gitignore": "cache/\n",
        ".gitattributes": GITATTRIBUTES,
    }
    if example:
        files["chunkers/quest.py"] = template("quest.py")
    (base / "chunkers").mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (base / name).write_text(content, encoding="utf-8")
    return [f"{SHIORI}/{name}" for name in files]


def agent_help(page: str) -> str:
    """The pages for agents ship with the tool, so they always fit the installed version."""
    text = (resources.files("shiori") / "help" / f"{page}.md").read_text(encoding="utf-8")
    code = template("quest.py").splitlines()
    example = "\n".join(line for line in code if not line.startswith("#")).replace("\n\n\n", "\n\n")
    return text.replace("@PRIVACY@", PRIVACY).replace("@EXAMPLE@", example.strip())
