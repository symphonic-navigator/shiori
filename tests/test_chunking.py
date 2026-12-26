import json
import time

import pytest
from conftest import script

from shiori import chunking
from shiori.builtin import markdown, text
from shiori.files import Glob


def use(repo, body, pattern="content/**/*.json"):
    repo.write(".shiori/chunkers/own.py", script(body))
    repo.write(".shiori/config.toml", f'version = 1\n[[source]]\npaths = ["{pattern}"]\nchunker = "own.py"\n')


ECHO = """
    import json, sys
    for row in sys.stdin:
        f = json.loads(row)
        print(json.dumps({"path": f["path"], "anchor": "all", "embed": f["content"], "payload": None}))
"""


# --- patterns ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("docs/**/*.md", "docs/a.md", True),
        ("docs/**/*.md", "docs/x/y/a.md", True),
        ("docs/*.md", "docs/x/a.md", False),
        ("docs/archive/**", "docs/archive/x/a.md", True),
        ("**/*.md", "a.md", True),
        ("a?.txt", "ab.txt", True),
        ("a?.txt", "a/.txt", False),
        ("[ab].txt", "b.txt", True),
        ("[!ab].txt", "b.txt", False),
        ("a.txt", "axtxt", False),
        ("a+(b).txt", "a+(b).txt", True),
    ],
)
def test_patterns(pattern, path, expected):
    assert Glob(pattern).matches(path) is expected


# --- scripts ----------------------------------------------------------------


def test_chunk_shows_what_a_script_makes(repo):
    result = repo.ok("chunk", "content/quests/tavern.json", "--json")
    assert [c["anchor"] for c in result.json["chunks"]] == ["quests/beer", "quests/cards", "quests/rats"]
    assert result.json["chunker"] == "quest.py"
    assert result.json["chunks"][0]["payload"]["id"] == "beer"
    human = repo.ok("chunk", "content/quests/tavern.json").out
    assert "quests/beer" in human and "Order a beer" in human


def test_chunk_accepts_a_path_relative_to_the_current_directory(repo, monkeypatch, capsys):
    from shiori.cli import main

    monkeypatch.chdir(repo.root / "content/quests")
    assert main(["chunk", "tavern.json"]) == 0
    assert "quests/beer" in capsys.readouterr().out


def test_chunk_of_a_file_no_source_covers(repo):
    repo.write("other.txt", "x")
    result = repo.run("chunk", "other.txt")
    assert result.code == 2 and "[[source]]" in result.err


def test_line_endings_and_bom_are_normalised(repo):
    use(repo, ECHO)
    repo.write("content/a.json", b"\xef\xbb\xbfone\r\ntwo\rthree")
    chunks = repo.ok("chunk", "content/a.json", "--json").json["chunks"]
    assert chunks[0]["embed"] == "one\ntwo\nthree"


def test_unusual_line_separators_in_the_output_do_not_split_a_row(repo):
    use(repo, ECHO.replace("json.dumps({", "json.dumps(ensure_ascii=False, obj={"))
    repo.write("content/a.json", "one\u2028two\x85three")
    assert repo.ok("chunk", "content/a.json", "--json").json["chunks"][0]["embed"] == "one\u2028two\x85three"


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("raise SystemExit('kaboom')", "kaboom"),
        ("print('not json')", "not json"),
        ("print('[1]')", "object"),
        ('print(\'{"path": "elsewhere"}\')', "elsewhere"),
        ('import json; print(json.dumps({"path": P, "embed": "x", "payload": 1}))', "anchor"),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "payload": 1}))', "embed"),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "embed": " ", "payload": 1}))', "embed"),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "embed": "x"}))', "payload"),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "embed": "x", "payload": 1, "line": "4"}))', "line"),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "embed": "x", "payload": 1, "lines": 4}))', "lines"),
        (
            'import json; r = json.dumps({"path": P, "anchor": "a", "embed": "x", "payload": 1}); print(r); print(r)',
            "twice",
        ),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "embed": "\\ud800", "payload": 1}))', "Unicode"),
        ('import json; print(json.dumps({"path": P, "anchor": "a", "embed": "x", "payload": float("nan")}))', "NaN"),
        ("import httpx", "httpx"),
        ("import other", "other"),
    ],
)
def test_bad_output_is_a_chunker_failure(repo, body, problem):
    repo.write(".shiori/chunkers/other.py", "")
    use(repo, "P = 'content/quests/mine.json'\n" + body)
    result = repo.run("chunk", "content/quests/mine.json")
    assert result.code == 4, result
    assert problem in result.err and "own.py" in result.err


def test_the_culprit_is_named(repo):
    use(
        repo,
        """
        import json, sys
        for row in sys.stdin:
            f = json.loads(row)
            print(json.dumps({"path": f["path"], "anchor": "a", "embed": json.loads(f["content"])["x"], "payload": 1}))
        """,
    )
    repo.write("content/good.json", '{"x": "fine"}')
    repo.write("content/bad.json", '{"y": "oops"}')
    result = repo.run("sync", "--dry-run")
    assert result.code == 4
    assert "content/bad.json" in result.err and "KeyError" in result.err
    assert "content/good.json" not in result.err


def test_a_hanging_script_is_stopped_and_the_culprit_named(repo, monkeypatch):
    monkeypatch.setattr(chunking, "TIMEOUT", 1.0)
    use(
        repo,
        """
        import json, sys, time
        for row in sys.stdin:
            f = json.loads(row)
            if "mine" in f["path"]:
                time.sleep(60)
        """,
    )
    started = time.monotonic()
    result = repo.run("sync", "--dry-run")
    assert result.code == 4 and time.monotonic() - started < 10
    assert "content/quests/mine.json" in result.err and "tavern" not in result.err


def test_a_script_that_only_fails_with_all_files(repo):
    use(repo, "import sys\nif len(list(sys.stdin)) > 1: sys.exit('too many')\n")
    result = repo.run("sync", "--dry-run")
    assert result.code == 4 and "one at a time" in result.err


def test_scripts_do_not_see_keys(repo, monkeypatch):
    monkeypatch.setenv("TENSORX_API_KEY", "secret")
    use(
        repo,
        """
        import json, os
        print(json.dumps({"path": "content/quests/mine.json", "anchor": "a", "payload": 1,
                          "embed": "seen:" + os.environ.get("TENSORX_API_KEY", "nothing")}))
        """,
    )
    assert repo.ok("chunk", "content/quests/mine.json", "--json").json["chunks"][0]["embed"] == "seen:nothing"


def test_many_files_take_one_process_and_under_a_second(repo):
    use(
        repo,
        """
        import json, os, sys
        for row in sys.stdin:
            f = json.loads(row)
            print(json.dumps({"path": f["path"], "anchor": "a", "embed": f["content"], "payload": os.getpid()}))
        """,
        "many/*.txt",
    )
    for i in range(1000):
        repo.write(f"many/{i}.txt", f"file {i}")
    from shiori.config import load
    from shiori.files import list_files

    started = time.monotonic()
    config = load(repo.root)
    collected = chunking.collect(config, list_files(repo.root))
    elapsed = time.monotonic() - started
    assert len(collected.chunks) == 1000
    assert len({c[0].payload for c in collected.chunks.values()}) == 1
    assert elapsed < 1, elapsed


# --- which files --------------------------------------------------------------


def listed(repo):
    from shiori.config import load
    from shiori.files import list_files

    collected = chunking.collect(load(repo.root), list_files(repo.root))
    return sorted(collected.chunks), collected


def test_ignored_files_symlinks_binaries_and_shiori_itself_are_left_out(repo):
    use(repo, ECHO, "**/*.txt")
    repo.write(".gitignore", "ignored.txt\n")
    repo.write("ignored.txt", "x")
    repo.write("plain.txt", "x")
    repo.write("binary.txt", b"a\0b")
    repo.write("sub/.shiori/notes.txt", "x")
    repo.write(".shiori/notes.txt", "x")
    (repo.root / "link.txt").symlink_to("plain.txt")
    paths, collected = listed(repo)
    assert paths == ["plain.txt"]
    assert any("binary.txt" in n for n in collected.notices)


def test_invalid_utf8_is_reported(repo):
    use(repo, ECHO, "**/*.txt")
    repo.write("latin.txt", "Käse".encode("latin-1"))
    repo.write("good.txt", "x")
    paths, collected = listed(repo)
    assert paths == ["good.txt"] and "UTF-8" in collected.failed["latin.txt"]


def test_the_first_matching_source_wins_and_exclude_works(repo):
    repo.write("docs/archive/old.md", "# Old\n\nx\n")
    repo.write(
        ".shiori/config.toml",
        'version = 1\n[[source]]\npaths = ["docs/**"]\nexclude = ["docs/archive/**"]\nchunker = "builtin:markdown"\n'
        '[[source]]\npaths = ["docs/**"]\nchunker = "builtin:text"\n',
    )
    _, collected = listed(repo)
    assert collected.chunks["docs/guide.md"][0].anchor == "Guide"
    assert collected.chunks["docs/archive/old.md"][0].anchor == "1"


def test_a_source_without_files_is_mentioned(repo):
    repo.write(".shiori/config.toml", 'version = 1\n[[source]]\npaths = ["dcos/**"]\nchunker = "builtin:text"\n')
    assert any("dcos/**" in n for n in listed(repo)[1].notices)


def test_no_exec_leaves_scripts_alone(repo):
    result = repo.run("chunk", "content/quests/tavern.json", "--no-exec")
    assert result.code == 2 and "--no-exec" in result.err


def test_a_chunk_above_the_input_limit_is_an_error(repo):
    use(repo, ECHO)
    repo.write("content/huge.json", "word " * 40000)
    result = repo.run("chunk", "content/huge.json")
    assert result.code == 4 and "32768" in result.err and "all" in result.err


# --- built-in chunkers ----------------------------------------------------------


def test_text_covers_everything_once():
    content = "\n\n".join(f"Paragraph {i}. " + "word " * 30 for i in range(40))
    pieces = list(text(content, size=100, pre_roll=0, post_roll=0))
    assert [p["anchor"] for p in pieces] == [str(i + 1) for i in range(len(pieces))]
    assert "".join("".join(p["embed"] for p in pieces).split()) == "".join(content.split())
    assert all(p["embed"].startswith("Paragraph") for p in pieces)
    assert all(len(p["embed"]) <= 400 for p in pieces)
    assert content.split("\n")[pieces[3]["line"] - 1].startswith(pieces[3]["payload"][:14])


def test_text_rolls_overlap_into_the_neighbours():
    content = " ".join(f"w{i}" for i in range(500))
    plain = list(text(content, size=100, pre_roll=0, post_roll=0))
    rolled = list(text(content, size=100, pre_roll=20, post_roll=20))
    assert [p["payload"] for p in plain] == [p["payload"] for p in rolled]
    middle = rolled[1]["embed"]
    assert plain[1]["embed"] in middle and len(middle) > len(plain[1]["embed"])
    assert set(middle.split()) <= set(content.split()), "rolls are cut between words"


def test_text_without_any_break_is_still_cut():
    assert len(list(text("x" * 1000, size=100, pre_roll=0, post_roll=0))) == 3


def test_empty_text_has_no_pieces():
    assert list(text(" \n\n ", size=100, pre_roll=0, post_roll=0)) == []


def test_markdown_splits_at_headings():
    content = script(
        """
        ---
        title: x
        ---
        Intro.

        # Guide

        ## Setup

        Do this.

        ```sh
        # not a heading
        ```

        ## Setup ##

        Do that.

        # Empty end
        """
    )
    pieces = list(markdown(content, size=400, pre_roll=50, post_roll=50))
    assert [p["anchor"] for p in pieces] == ["(top)", "Guide/Setup", "Guide/Setup (2)", "Empty end"]
    assert "# not a heading" in pieces[1]["payload"]
    assert pieces[1]["embed"].startswith("Guide > Setup")
    assert content.split("\n")[pieces[1]["line"] - 1] == "## Setup"


def test_long_markdown_sections_are_numbered():
    content = "# A\n\n" + "\n\n".join("word " * 40 for _ in range(10))
    anchors = [p["anchor"] for p in markdown(content, size=100, pre_roll=0, post_roll=0)]
    assert anchors[:2] == ["A#1", "A#2"] and len(set(anchors)) == len(anchors)


def test_markdown_anchors_stay_unique():
    content = "# A\n\nx\n\n# A (2)\n\ny\n\n# A\n\nz\n"
    anchors = [p["anchor"] for p in markdown(content, size=100, pre_roll=0, post_roll=0)]
    assert len(set(anchors)) == 3


def test_init_example_works(bare_repo):
    bare_repo.ok("init", "--example", "quest-json")
    bare_repo.quests("content/quests/a.json", beer="Order a beer.")
    chunks = bare_repo.ok("chunk", "content/quests/a.json", "--json").json["chunks"]
    assert chunks[0]["anchor"] == "quests/beer"


def test_init_prints_the_privacy_notice_and_never_overwrites(bare_repo):
    assert "plain text" in bare_repo.ok("init").out
    again = bare_repo.run("init")
    assert again.code == 2 and "already" in again.err


def test_json_output_is_a_single_document(repo):
    json.loads(repo.ok("chunk", "docs/guide.md", "--json").out)
