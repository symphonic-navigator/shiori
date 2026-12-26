import json
import shutil
import subprocess
import sys

import pytest
from conftest import CONFIG, point

QUESTION = "order a beer from the barkeeper"


def queries(repo):
    return sorted((repo.root / ".shiori/queries").glob("*.json"))


def test_the_beer(synced, fake):
    result = synced.ok("search", QUESTION, "--json").json
    assert result["schema"] == 1 and result["mode"] == "meaning"
    top = result["hits"][0]
    assert (top["path"], top["anchor"]) == ("content/quests/tavern.json", "quests/beer")
    assert top["payload"]["id"] == "beer" and top["cut"] is False and 0 < top["score"] <= 1
    assert result["not_searched"] == [] and result["notices"] == []
    scores = [h["score"] for h in result["hits"]]
    assert scores == sorted(scores, reverse=True)


def test_human_output_shows_place_score_and_payload(synced):
    out = synced.ok("search", QUESTION).out
    assert "content/quests/tavern.json" in out and "quests/beer" in out and "0." in out
    guide = synced.ok("search", "hit things with a sword").out
    assert "docs/guide.md:5" in guide


def test_top_and_path(synced):
    assert len(synced.ok("search", QUESTION, "--top", "2", "--json").json["hits"]) == 2
    for scope in ("docs", "docs/", "./docs/guide.md", "docs/*.md"):
        hits = synced.ok("search", QUESTION, "--path", scope, "--json").json["hits"]
        assert {h["path"] for h in hits} == {"docs/guide.md"}, scope
    nothing = synced.ok("search", QUESTION, "--path", "nowhere", "--json").json
    assert nothing["hits"] == [] and "nowhere" in nothing["notices"][0]


@pytest.mark.parametrize("args", [["search"], ["search", "  "], ["search", "x", "--top", "0"]])
def test_wrong_usage(synced, args):
    assert synced.run(*args).code == 2


def test_the_question_gets_the_instruction_and_documents_do_not(repo, fake):
    repo.ok("sync")
    assert not any(t.startswith("Instruct:") for t in fake.texts)
    fake.forget()
    repo.ok("search", "  Order a   BEER ")
    assert fake.texts == [
        "Instruct: Given a question about this project, retrieve the passages that answer it\nQuery:order a beer"
    ]


def test_a_fresh_clone_embeds_the_question_and_nothing_else(synced, fake, tmp_path):
    clone = synced.clone(tmp_path / "clone")
    clone.ok("search", QUESTION)
    assert [len(r["texts"]) for r in fake.requests] == [1]
    clone.commit("question")
    fake.forget()
    second = clone.clone(tmp_path / "second")
    second.ok("search", f"  {QUESTION.upper()} ")
    assert fake.requests == []


def test_a_cached_question_needs_no_provider(synced, monkeypatch):
    synced.ok("search", QUESTION)
    monkeypatch.delenv("SHIORI_PROVIDER")
    monkeypatch.delenv("SHIORI_AUTH")
    assert synced.ok("search", QUESTION, "--json").json["mode"] == "meaning"


def test_the_query_file(synced):
    synced.ok("search", " Where is   the BEER? ")
    (path,) = queries(synced)
    data = json.loads(path.read_text())
    assert list(data) == ["format", "space", "question", "date", "provider", "vector"]
    assert data["question"] == "where is the beer?" and data["provider"] == "tensorx"


def test_search_never_changes_shards(synced, fake):
    before = synced.snapshot()
    synced.quests("content/quests/new.json", dragon="Tame the red dragon.")
    hit = synced.ok("search", "tame the red dragon", "--json").json["hits"][0]
    assert hit["anchor"] == "quests/dragon"
    after = {k: v for k, v in synced.snapshot().items() if not k.startswith("queries/")}
    assert after == before
    fake.forget()
    synced.ok("search", "tame the red dragon")
    assert fake.requests == [], "the vector of the changed chunk is in the local cache"
    synced.ok("sync")
    assert fake.requests == [], "sync takes it from there"


def test_removed_content_is_not_found(synced):
    (synced.root / "content/quests/tavern.json").unlink()
    hits = synced.ok("search", QUESTION, "--json").json["hits"]
    assert "content/quests/tavern.json" not in {h["path"] for h in hits}


def test_payloads_are_cut(synced):
    synced.quests("content/quests/long.json", saga="A saga about a whale. " + "whale " * 400)
    synced.ok("sync")
    hit = synced.ok("search", "saga about a whale", "--json").json["hits"][0]
    assert hit["cut"] is True and isinstance(hit["payload"], str) and len(hit["payload"]) <= 1200
    assert "--full" in synced.ok("search", "saga about a whale").out
    full = synced.ok("search", "saga about a whale", "--json", "--full").json["hits"][0]
    assert full["cut"] is False and full["payload"]["id"] == "saga"


# --- query cache settings ------------------------------------------------------------


def settings(repo, text):
    repo.write(".shiori/config.toml", CONFIG.replace("[[source]]", f"[query_cache]\n{text}\n\n[[source]]", 1))


def test_questions_can_stay_local(synced, fake):
    settings(synced, "commit = false")
    synced.ok("search", QUESTION)
    fake.forget()
    synced.ok("search", QUESTION)
    assert queries(synced) == [] and fake.requests == []


def test_questions_can_be_forgotten(synced, fake):
    settings(synced, "enabled = false")
    synced.ok("search", QUESTION)
    fake.forget()
    synced.ok("search", QUESTION)
    assert queries(synced) == [] and len(fake.requests) == 1


def test_sync_removes_the_oldest_questions(synced):
    for i in range(4):
        synced.ok("search", f"question {i}")
    for path in queries(synced):
        data = json.loads(path.read_text())
        day = 10 + int(data["question"][-1])
        path.write_text(path.read_text().replace(data["date"], f"2026-01-{day}"))
    settings(synced, "limit = 2")
    synced.ok("sync")
    assert sorted(json.loads(p.read_text())["question"] for p in queries(synced)) == ["question 2", "question 3"]


def test_different_questions_on_two_branches_merge_cleanly(synced, fake):
    for name in ("one", "two"):
        synced.git("checkout", "-q", "-b", name, "master")
        synced.ok("search", f"question from {name}")
        synced.commit(name)
    synced.git("merge", "-q", "one")
    fake.forget()
    synced.ok("search", "question from one")
    synced.ok("search", "question from two")
    assert fake.requests == []


def test_the_same_question_on_two_branches_is_repaired(synced, fake, monkeypatch):
    for name, provider in (("one", "tensorx"), ("two", "nanogpt")):
        synced.git("checkout", "-q", "-b", name, "master")
        monkeypatch.setenv("SHIORI_PROVIDER", provider)
        synced.ok("search", QUESTION)
        synced.commit(name)
    assert "CONFLICT" in synced.git("merge", "one", check=False)
    fake.forget()
    assert synced.ok("search", QUESTION, "--json").json["mode"] == "meaning"
    assert synced.run("check").code == 1
    synced.ok("sync")
    assert "<<<<" not in queries(synced)[0].read_text() and fake.requests == []
    synced.ok("check")


def test_a_rebuild_removes_questions_of_the_old_space(synced):
    synced.ok("search", QUESTION)
    synced.write(".shiori/config.toml", CONFIG.replace("1024", "512"))
    synced.ok("sync", "--rebuild", "--yes")
    assert queries(synced) == []


# --- without a provider ------------------------------------------------------------------


def test_without_a_provider_words_answer_and_say_so(synced, monkeypatch):
    point(monkeypatch, "tensorx", "http://127.0.0.1:9/embeddings")
    result = synced.ok("search", QUESTION, "--json").json
    assert result["mode"] == "words" and result["hits"][0]["anchor"] == "quests/beer"
    assert "by words" in result["notices"][0]
    human = synced.ok("search", QUESTION)
    assert "by words" in human.err and "quests/beer" in human.out
    assert queries(synced) == []


def test_words_on_request_ask_nobody(synced, fake):
    result = synced.ok("search", "Barkeeper", "--words", "--json").json
    assert result["mode"] == "words" and [h["anchor"] for h in result["hits"]] == ["quests/beer"]
    assert fake.requests == []


def test_words_work_before_the_first_sync(repo):
    assert repo.ok("search", "barkeeper", "--words", "--json").json["hits"]
    result = repo.run("search", "barkeeper")
    assert result.code == 2 and "shiori sync" in result.err


def test_files_that_could_not_be_embedded_are_named(synced, fake):
    synced.ok("search", QUESTION)
    synced.quests("content/quests/new.json", new="Something new.")
    fake.fail_after = 0
    result = synced.ok("search", QUESTION, "--json").json
    assert result["mode"] == "meaning" and result["hits"][0]["anchor"] == "quests/beer"
    assert result["not_searched"] == ["content/quests/new.json"]
    assert "content/quests/new.json" in synced.ok("search", QUESTION).err


def test_unusable_files_are_named(synced):
    synced.write("docs/latin.md", "# Käse".encode("latin-1"))
    assert synced.ok("search", QUESTION, "--json").json["not_searched"] == ["docs/latin.md"]


def test_no_exec_names_what_is_left_out(synced):
    synced.write(".shiori/chunkers/quest.py", "raise SystemExit('must not run')")
    result = synced.ok("search", QUESTION, "--no-exec", "--json").json
    assert "content/quests/tavern.json" in result["not_searched"]
    assert {h["path"] for h in result["hits"]} == {"docs/guide.md"}


def test_a_new_provider_is_checked_with_the_first_question(synced, fake, monkeypatch):
    before = synced.snapshot()[("space.json")]
    monkeypatch.setenv("SHIORI_PROVIDER", "nanogpt")
    synced.ok("search", QUESTION)
    assert [len(r["texts"]) for r in fake.requests] == [4], "question and probes in one request"
    fake.forget()
    synced.ok("search", "another question")
    assert [len(r["texts"]) for r in fake.requests] == [1]
    assert synced.snapshot()["space.json"] == before


# --- eval ---------------------------------------------------------------------------------

EVAL = """\
[[question]]
ask = "order a beer from the barkeeper"
expect = "content/quests/tavern.json#quests/beer"

[[question]]
ask = "how do I hit things with a sword"
expect = ["docs/guide.md", "content/quests/mine.json"]
"""


def test_eval(synced):
    synced.write(".shiori/eval.toml", EVAL)
    result = synced.ok("eval")
    assert "2 of 2" in result.out and "words" in result.out
    data = synced.ok("eval", "--json").json
    assert data["meaning"]["found"] == 2 and data["questions"][0]["rank_meaning"] == 1


def test_eval_fails_when_a_question_misses(synced):
    synced.write(".shiori/eval.toml", "top = 1\n" + EVAL.replace("quests/beer", "quests/rats"))
    result = synced.run("eval")
    assert result.code == 1 and "1 of 2" in result.out


def test_eval_can_accept_a_known_miss(synced):
    text = EVAL.replace("quests/beer", "quests/rats")
    synced.write(".shiori/eval.toml", "top = 1\nminimum = 1\n" + text)
    assert "1 of 2" in synced.ok("eval").out
    synced.write(".shiori/eval.toml", "top = 1\nminimum = 3\n" + text)
    assert synced.run("eval").code == 2


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (EVAL.replace("quests/beer", "quests/wine"), "quests/wine"),
        ("", "[[question]]"),
        ('[[question]]\nask = "x"\n', "expect"),
        ("top = 0\n" + EVAL, "top"),
    ],
)
def test_wrong_eval_files(synced, text, problem):
    synced.write(".shiori/eval.toml", text)
    result = synced.run("eval")
    assert result.code == 2 and problem in result.err


def test_eval_without_a_file_or_provider(synced, fake):
    assert "eval.toml" in synced.run("eval").err
    synced.write(".shiori/eval.toml", EVAL)
    fake.fail_after = 0
    assert synced.run("eval").code == 3


# --- the program ----------------------------------------------------------------------------


def test_start_up_loads_neither_numpy_nor_httpx(synced):
    code = (
        "import sys; from shiori.cli import main; assert main(['check']) == 0; "
        "assert main(['search', '--words', 'beer']) == 0; "
        "assert not {'numpy', 'httpx'} & set(sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=synced.root, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_a_reader_that_stops_early_is_no_error(synced):
    done = subprocess.run(
        f"set -o pipefail; {sys.executable} -m shiori search --words 'the a' --full | head -n 1",
        shell=True,
        executable=shutil.which("bash"),
        cwd=synced.root,
        capture_output=True,
        text=True,
    )
    assert "Traceback" not in done.stderr and "BrokenPipe" not in done.stderr


def test_the_cache_is_safe_for_parallel_use(synced):
    from concurrent.futures import ThreadPoolExecutor

    from shiori.cache import Cache
    from shiori.config import load

    shutil.rmtree(synced.root / ".shiori/cache")
    config = load(synced.root)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: Cache(config).add_vectors("s", [(f"h{i}", "p", "v")]), range(40)))
    assert len(Cache(config).vectors("s")) == 40
