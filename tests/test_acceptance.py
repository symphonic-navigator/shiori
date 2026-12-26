"""Acceptance tests of docs/spec.md, section 15, that need the example or real providers.

The others: 3 to 7, 11 in test_sync.py; 2, 8, 10 in test_search.py; 9 in test_providers.py;
12 in test_config.py; 13 in test_chunking.py; 14 in test_integrations.py.
"""

import os
import shutil
from pathlib import Path

import pytest
from conftest import Repo

EXAMPLE = Path(__file__).parent.parent / "examples/quests"
BEER = ("content/quests/act1/tavern.json", "quests/thirsty-work")
ENGLISH = "In which quest did I order a beer from the barkeeper in the tavern?"
GERMAN = "In welcher Quest habe ich beim Wirt in der Taverne ein Bier bestellt?"


@pytest.fixture
def example(tmp_path, capsys, monkeypatch):
    root = tmp_path / "quests"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("cache"))
    repo = Repo(root, capsys, monkeypatch)
    repo.git("init", "-q", "-b", "master")
    repo.commit("example")
    return repo


@pytest.mark.parametrize("question", [ENGLISH, GERMAN])
def test_the_beer(example, question):
    """With the committed vectors of the real model, and no provider at all."""
    hit = example.ok("search", question, "--json").json["hits"][0]
    assert (hit["path"], hit["anchor"]) == BEER


def test_meaning_beats_words_over_200_quests_and_20_questions(example):
    assert "200 chunks" in example.ok("check").out
    result = example.ok("eval", "--json").json
    assert result["total"] == 20
    assert result["meaning"]["found"] > result["words"]["found"]
    assert result["meaning"]["first"] > result["words"]["first"]


live = [pytest.mark.live, pytest.mark.skipif(not os.environ.get("SHIORI_LIVE"), reason="set SHIORI_LIVE=1")]
providers = pytest.mark.parametrize("provider", ["tensorx", "nanogpt"])


@pytest.fixture
def access(monkeypatch, request):
    monkeypatch.setenv("SHIORI_AUTH", "proxy")
    monkeypatch.setenv("SHIORI_PROVIDER", request.getfixturevalue("provider"))


class TestLive:
    pytestmark = live

    @providers
    def test_doctor(self, example, access, provider):
        out = example.ok("doctor").out
        assert "same vector space" in out and "FAIL" not in out

    @providers
    @pytest.mark.parametrize("question", [ENGLISH, GERMAN])
    def test_the_beer_with_a_fresh_question(self, example, access, provider, question):
        shutil.rmtree(example.root / ".shiori/queries")
        result = example.ok("search", question, "--json").json
        assert result["mode"] == "meaning"
        assert (result["hits"][0]["path"], result["hits"][0]["anchor"]) == BEER

    @providers
    def test_new_content_from_either_provider(self, example, access, provider):
        example.quests("content/quests/new.json", toast="Teach the toaster to sing opera.")
        example.ok("sync")
        example.ok("check")
        example.ok("sync")
        hit = example.ok("search", "kitchen appliance performing music", "--json").json["hits"][0]
        assert hit["anchor"] == "quests/toast"
