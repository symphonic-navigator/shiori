from __future__ import annotations

import json
import os
import subprocess
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest
from fake import FakeProvider

from shiori import providers
from shiori.cli import main

QUEST_CHUNKER = """\
import json, sys

for row in sys.stdin:
    file = json.loads(row)
    for quest in json.loads(file["content"])["quests"]:
        print(json.dumps({
            "path": file["path"],
            "anchor": f"quests/{quest['id']}",
            "embed": f"{quest['title']}. {quest['summary']}",
            "payload": quest,
        }))
"""

CONFIG = """\
version = 1

[model]
id = "qwen3-embedding-8b"
dimensions = 1024
query_instruction = "Given a question about this project, retrieve the passages that answer it"

[[source]]
paths = ["content/quests/**/*.json"]
chunker = "quest.py"

[[source]]
paths = ["docs/**/*.md"]
exclude = ["docs/archive/**"]
chunker = "builtin:markdown"
"""


class Result:
    def __init__(self, code: int, out: str, err: str):
        self.code, self.out, self.err = code, out, err

    @property
    def json(self):
        return json.loads(self.out)

    def __repr__(self) -> str:
        return f"exit {self.code}\n--- stdout\n{self.out}\n--- stderr\n{self.err}"


class Repo:
    """A Git repository in a temporary directory, driven through the command line entry point."""

    def __init__(self, root: Path, capsys, monkeypatch):
        self.root, self._capsys, self._monkeypatch = root, capsys, monkeypatch

    def git(self, *args: str, check: bool = True) -> str:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        if check and done.returncode:
            raise AssertionError(f"git {args}: {done.stdout}{done.stderr}")
        return done.stdout

    def write(self, path: str, content: str | bytes) -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode())
        return target

    def read(self, path: str) -> str:
        return (self.root / path).read_text()

    def quests(self, path: str, **summaries: str) -> None:
        quests = [{"id": k, "title": k.title(), "summary": v} for k, v in summaries.items()]
        self.write(path, json.dumps({"quests": quests}, indent=2) + "\n")

    def commit(self, message: str = "change") -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def run(self, *args: str) -> Result:
        self._monkeypatch.chdir(self.root)
        self._capsys.readouterr()
        code = main(list(args))
        out, err = self._capsys.readouterr()
        return Result(code, out, err)

    def ok(self, *args: str) -> Result:
        result = self.run(*args)
        assert result.code == 0, result
        return result

    def clone(self, target: Path) -> Repo:
        subprocess.run(["git", "clone", "-q", str(self.root), str(target)], check=True)
        return Repo(target, self._capsys, self._monkeypatch)

    def snapshot(self) -> dict[str, bytes]:
        """Every file below .shiori/ except the local cache."""
        base = self.root / ".shiori"
        return {
            str(p.relative_to(base)): p.read_bytes()
            for p in sorted(base.rglob("*"))
            if p.is_file() and "cache" not in p.relative_to(base).parts
        }


@pytest.fixture(autouse=True)
def clean_environment(request, tmp_path_factory, monkeypatch):
    """No test sees the developer's keys, provider choice or Git settings."""
    for name in list(os.environ):
        if name.startswith("SHIORI_") and name != "SHIORI_LIVE" or name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setattr(providers, "BACKOFF", 0.01)
    if not request.node.get_closest_marker("live"):
        for name in providers.BUILTIN:
            point(monkeypatch, name, "http://127.0.0.1:9/embeddings")  # nobody listens there


def point(monkeypatch, name: str, url: str) -> None:
    monkeypatch.setitem(providers.BUILTIN, name, replace(providers.BUILTIN[name], url=url))


@pytest.fixture
def fake(monkeypatch, clean_environment):
    """Both built-in providers, served by a fake. TensorX is the chosen one."""
    server = FakeProvider()
    for name in providers.BUILTIN:
        point(monkeypatch, name, server.url(name))
    monkeypatch.setenv("SHIORI_PROVIDER", "tensorx")
    monkeypatch.setenv("SHIORI_AUTH", "proxy")
    yield server
    server.close()


@pytest.fixture
def synced(repo, fake) -> Repo:
    """The example repository, synced and committed, with the provider's log empty."""
    repo.ok("sync")
    repo.commit("vectors")
    fake.forget()
    return repo


@pytest.fixture
def bare_repo(tmp_path, capsys, monkeypatch) -> Repo:
    root = tmp_path / "repo"
    root.mkdir()
    repo = Repo(root, capsys, monkeypatch)
    repo.git("init", "-q", "-b", "master")
    return repo


@pytest.fixture
def repo(bare_repo) -> Repo:
    bare_repo.ok("init")
    bare_repo.write(".shiori/config.toml", CONFIG)
    bare_repo.write(".shiori/chunkers/quest.py", QUEST_CHUNKER)
    bare_repo.quests(
        "content/quests/tavern.json",
        beer="Order a beer from the barkeeper in the tavern.",
        cards="Win a round of cards against the sailor.",
        rats="Clear the cellar of rats.",
    )
    bare_repo.quests("content/quests/mine.json", ore="Fetch iron ore for the smith.")
    bare_repo.write("docs/guide.md", "# Guide\n\nHow to play.\n\n## Combat\n\nHit things with a sword.\n")
    bare_repo.commit("content")
    return bare_repo


def script(body: str) -> str:
    return textwrap.dedent(body).lstrip()
