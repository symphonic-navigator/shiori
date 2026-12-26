import re
import tomllib
from pathlib import Path

from conftest import QUEST_CHUNKER

from shiori import __version__
from shiori.models import estimate_tokens
from shiori.setup import PRIVACY

ROOT = Path(__file__).parent.parent


def test_daily_help_is_short_and_complete(bare_repo):
    out = bare_repo.ok("--agent-help").out
    assert estimate_tokens(out) <= 600
    for word in (
        "shiori search",
        "shiori sync",
        "shiori check",
        "conflict",
        "Exit codes",
        "--agent-help setup",
        "--json",
    ):
        assert word in out, word


def test_setup_help_is_a_procedure(bare_repo):
    out = bare_repo.ok("--agent-help", "setup").out
    assert PRIVACY in out
    assert QUEST_CHUNKER.strip() in out
    for word in ("Wait for", "eval.toml", "trust", "docs/claude-code.md", "subagents", "vectors/", "CLAUDE.md"):
        assert word in out, word
    steps = [int(n) for n in re.findall(r"^(\d)\. ", out, re.M)]
    assert steps[:7] == [1, 2, 3, 4, 5, 6, 7]


def test_unknown_help_page(bare_repo):
    result = bare_repo.run("--agent-help", "nonsense")
    assert result.code == 2 and "setup" in result.err


def test_help_names_every_command_and_the_exit_codes(bare_repo):
    out = bare_repo.ok("--help").out
    for word in ("init", "sync", "search", "check", "chunk", "eval", "doctor", "--agent-help", "4 a chunker failed"):
        assert word in " ".join(out.split()), word


def test_every_command_shown_in_the_help_exists():
    from shiori.cli import parser

    known = set(next(a for a in parser()._actions if a.dest == "command").choices)
    pages = [ROOT / "README.md", ROOT / "docs/claude-code.md", *(ROOT / "src/shiori/help").glob("*.md")]
    for page in pages:
        for block in re.findall(r"`shiori ([a-z]+)", page.read_text()):
            assert block in known, f"{page.name}: shiori {block}"


def test_the_readme_gives_the_privacy_notice_and_the_warnings():
    text = (ROOT / "README.md").read_text()
    assert PRIVACY in text.replace("> ", "")
    for word in ("trust", "network secret", "bookmark manager", "docs/claude-code.md", "subagents"):
        assert word in text, word


def test_the_version_is_the_same_everywhere():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert __version__ == project
    places = [
        "README.md",
        "install.sh",
        "docs/claude-code.md",
        "integrations/claude-code/setup-script.sh",
        "integrations/claude-code/ensure-shiori.sh",
    ]
    for place in places:
        found = set(re.findall(r"\bv?(\d+\.\d+\.\d+)\b", (ROOT / place).read_text()))
        assert found == {project}, place


def test_the_documentation_shows_the_real_scripts():
    page = (ROOT / "docs/claude-code.md").read_text()
    for name in ("setup-script.sh", "settings.json"):
        assert (ROOT / "integrations/claude-code" / name).read_text().strip() in page, name


def test_links_between_the_documents_lead_somewhere():
    for page in [ROOT / "README.md", *(ROOT / "docs").rglob("*.md"), *(ROOT / "examples").rglob("README.md")]:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", page.read_text()):
            assert (page.parent / target).exists(), f"{page.name}: {target}"
