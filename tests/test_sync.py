import fcntl
import json
import re
import shutil

import pytest
from conftest import CONFIG

from shiori import sync as sync_module


def shard(repo, path="content/quests/tavern.json"):
    return json.loads(repo.read(f".shiori/vectors/{path}.json"))


def test_first_sync_writes_shards_space_and_lock(repo, fake):
    result = repo.ok("sync")
    assert "6 embedded" in result.out
    data = shard(repo)
    assert list(data) == ["format", "space", "chunks"]
    assert data["space"] == "qwen3-embedding-8b/1024"
    assert [c["anchor"] for c in data["chunks"]] == ["quests/beer", "quests/cards", "quests/rats"]
    assert list(data["chunks"][0]) == ["anchor", "hash", "provider", "vector"]
    assert data["chunks"][0]["provider"] == "tensorx"
    raw = (repo.root / ".shiori/vectors/content/quests/tavern.json.json").read_bytes()
    assert raw.endswith(b"}\n") and b"\r" not in raw and b'\n  "space"' in raw
    space = json.loads(repo.read(".shiori/space.json"))
    assert space["providers"] == ["tensorx"] and len(space["probes"]) == 3
    lock = repo.read(".shiori/chunkers.lock").splitlines()
    assert lock[0] == "builtin:markdown 1" and re.fullmatch(r"quest\.py sha256:[0-9a-f]{64}", lock[1])


def test_vectors_are_shortened_and_normalised_by_shiori(repo, fake):
    import numpy as np
    from fake import embed

    from shiori.vectors import decode

    repo.ok("sync")
    vector = decode([shard(repo)["chunks"][0]["vector"]])[0]
    expected = embed("Beer. Order a beer from the barkeeper in the tavern.")[:1024]
    assert vector.shape == (1024,)
    assert np.allclose(vector, expected / np.linalg.norm(expected), atol=1e-3)
    assert abs(np.linalg.norm(vector) - 1) < 1e-3


def test_quiet_sync(synced, fake):
    before = synced.snapshot()
    assert "Up to date" in synced.ok("sync").out
    assert synced.snapshot() == before and fake.requests == []


def test_a_quiet_sync_needs_no_provider(synced, monkeypatch):
    monkeypatch.delenv("SHIORI_PROVIDER")
    monkeypatch.delenv("SHIORI_AUTH")
    synced.ok("sync")


def test_small_change_changes_one_chunk(synced, fake):
    before = shard(synced)["chunks"]
    synced.quests(
        "content/quests/tavern.json",
        beer="Order a beer from the barkeeper in the tavern.",
        cards="Lose a round of cards against the sailor.",
        rats="Clear the cellar of rats.",
    )
    synced.ok("sync")
    after = shard(synced)["chunks"]
    assert [a == b for a, b in zip(before, after, strict=True)] == [True, False, True]
    assert fake.texts == ["Cards. Lose a round of cards against the sailor."]
    changed = synced.git("status", "--porcelain").split()
    assert sorted(changed[1::2]) == [
        ".shiori/vectors/content/quests/tavern.json.json",
        "content/quests/tavern.json",
    ]


def test_a_changed_comment_in_a_chunker_changes_only_the_lock(synced, fake):
    before = synced.snapshot()
    synced.write(".shiori/chunkers/quest.py", "# hello\n" + synced.read(".shiori/chunkers/quest.py"))
    result = synced.ok("sync")
    assert "quest.py changed" in result.out and "0 of 4" in result.out
    after = synced.snapshot()
    assert {k for k in after if after[k] != before[k]} == {"chunkers.lock", "chunkers/quest.py"}
    assert fake.requests == []


def test_moved_files_cost_nothing(synced, fake):
    (synced.root / "content/quests/act1").mkdir()
    synced.git("mv", "content/quests/tavern.json", "content/quests/act1/inn.json")
    synced.ok("sync")
    assert fake.requests == []
    assert not (synced.root / ".shiori/vectors/content/quests/tavern.json.json").exists()
    assert len(shard(synced, "content/quests/act1/inn.json")["chunks"]) == 3


def many(repo, count, folder="content/quests"):
    for i in range(count):
        repo.quests(f"{folder}/q{i}.json", **{f"q{i}": f"Quest number {i} about thing{i}."})


def test_a_mistyped_pattern_stops_the_sync(synced, fake):
    many(synced, 20)
    synced.ok("sync")
    before = synced.snapshot()
    synced.write(".shiori/config.toml", CONFIG.replace("content/quests/**", "contnt/quests/**"))
    result = synced.run("sync")
    assert result.code == 2 and "--prune" in result.err and "22" in result.err
    after = synced.snapshot()
    assert {k for k in after if after[k] != before[k]} == {"config.toml"}
    synced.ok("sync", "--prune")
    assert not (synced.root / ".shiori/vectors/content").exists()


def test_moving_a_whole_directory_does_not_stop_the_sync(synced, fake):
    many(synced, 20)
    synced.ok("sync")
    fake.forget()
    (synced.root / "content/quests").rename(synced.root / "content/tmp")
    (synced.root / "content/quests").mkdir()
    (synced.root / "content/tmp").rename(synced.root / "content/quests/act1")
    result = synced.ok("sync")
    assert "22 removed" in result.out and fake.requests == []


def test_a_few_orphans_are_just_removed(synced):
    many(synced, 9)
    synced.ok("sync")
    for i in range(9):
        (synced.root / f"content/quests/q{i}.json").unlink()
    assert "9 removed" in synced.ok("sync").out


def test_a_file_without_chunks_has_no_shard(synced):
    synced.write("content/quests/mine.json", '{"quests": []}')
    synced.ok("sync")
    assert not (synced.root / ".shiori/vectors/content/quests/mine.json.json").exists()
    synced.ok("check")


def test_an_unusable_file_keeps_its_shard_and_is_reported(synced):
    synced.write(
        ".shiori/chunkers/quest.py",
        synced.read(".shiori/chunkers/quest.py").replace(
            "    for quest",
            '    if "broken" in file["content"]:\n'
            '        print(json.dumps({"path": file["path"], "error": "is broken"}))\n'
            "        continue\n"
            "    for quest",
        ),
    )
    before = shard(synced)
    synced.write("content/quests/tavern.json", "broken")
    synced.quests("content/quests/new.json", new="Something new.")
    result = synced.run("sync")
    assert result.code == 4 and "tavern.json: is broken" in result.err
    assert shard(synced) == before
    assert shard(synced, "content/quests/new.json")
    assert synced.run("check").code == 1


def test_the_same_text_is_embedded_once(synced, fake):
    synced.quests("content/quests/a.json", same="Say hello.")
    synced.quests("content/quests/b.json", same="Say hello.")
    synced.ok("sync")
    assert fake.texts == ["Same. Say hello."]


def test_dry_run_changes_nothing_and_asks_nobody(repo, fake):
    before = repo.snapshot()
    result = repo.ok("sync", "--dry-run")
    assert "6 texts" in result.out and "tokens" in result.out
    assert repo.snapshot() == before and fake.requests == []


def test_an_aborted_sync_resumes(repo, fake, monkeypatch):
    monkeypatch.setattr(sync_module, "BATCH_TEXTS", 2)
    monkeypatch.setattr(sync_module, "PARALLEL", 1)
    fake.fail_after = 2  # the probes and the first batch
    result = repo.run("sync")
    assert result.code == 3 and "2 of 6" in result.err
    assert not (repo.root / ".shiori/vectors").exists()
    fake.fail_after = None
    fake.forget()
    repo.ok("sync")
    assert len(fake.texts) == 4


def test_a_failure_with_many_batches_waiting_ends_soon(repo, fake, monkeypatch):
    import threading

    many(repo, 60)
    monkeypatch.setattr(sync_module, "BATCH_TEXTS", 1)
    monkeypatch.setattr(sync_module, "PARALLEL", 2)
    fake.fail_after = 3
    results = []
    run = threading.Thread(target=lambda: results.append(repo.run("sync")), daemon=True)
    run.start()
    run.join(timeout=15)
    assert results and results[0].code == 3
    assert len(fake.requests) < 25, "the waiting batches are not sent any more"


def test_one_sync_at_a_time(synced):
    (synced.root / ".shiori/cache").mkdir(exist_ok=True)
    with open(synced.root / ".shiori/cache/sync.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = synced.run("sync")
    assert result.code == 2 and "Another sync" in result.err


# --- rebuild ------------------------------------------------------------------


def test_changing_the_dimensions_needs_a_rebuild(synced, fake):
    synced.write(".shiori/config.toml", CONFIG.replace("1024", "512"))
    for command in ("sync", "check"):
        result = synced.run(command)
        assert result.code == (2 if command == "sync" else 1)
        assert "--rebuild" in result.err + result.out
    refused = synced.run("sync", "--rebuild")
    assert refused.code == 2 and "--yes" in refused.err and "tokens" in refused.err
    assert fake.requests == []
    synced.ok("sync", "--rebuild", "--yes")
    assert len(fake.texts) == 6
    assert shard(synced)["space"] == "qwen3-embedding-8b/512"
    synced.ok("check")
    fake.forget()
    synced.ok("sync")
    assert fake.requests == []


def test_an_aborted_rebuild_resumes(synced, fake, monkeypatch):
    monkeypatch.setattr(sync_module, "BATCH_TEXTS", 2)
    monkeypatch.setattr(sync_module, "PARALLEL", 1)
    fake.fail_after = 2
    assert synced.run("sync", "--rebuild", "--yes").code == 3
    fake.fail_after = None
    fake.forget()
    synced.ok("sync", "--rebuild", "--yes")
    assert len(fake.texts) == 4
    fake.forget()
    synced.ok("sync", "--rebuild", "--yes")
    assert len(fake.texts) == 6, "a finished rebuild starts from scratch the next time"


# --- damaged and newer files ----------------------------------------------------


def test_newer_formats_are_refused(synced):
    path = ".shiori/vectors/content/quests/tavern.json.json"
    good = synced.read(path)
    synced.write(path, good.replace('"format": 1', '"format": 2'))
    for command in (["sync"], ["check"], ["search", "beer"]):
        result = synced.run(*command)
        assert result.code == 2 and "newer" in result.err
    synced.write(path, good)
    synced.write(".shiori/space.json", synced.read(".shiori/space.json").replace('"format": 1', '"format": 2'))
    assert "newer" in synced.run("sync").err


@pytest.mark.parametrize("damage", ["", "nonsense", "[]", '{"format": 1, "chunks": 3}'])
def test_a_damaged_shard_is_made_anew(synced, fake, damage):
    path = ".shiori/vectors/content/quests/tavern.json.json"
    good = synced.read(path)
    synced.write(path, damage)
    assert synced.run("check").code == 1
    synced.ok("sync")
    assert synced.read(path) == good and fake.texts == [], "the local cache still has the vectors"


def test_a_damaged_vector_is_not_used(synced, fake):
    path = ".shiori/vectors/content/quests/mine.json.json"
    good = synced.read(path)
    synced.write(path, re.sub(r'"vector": "....', '"vector": "', good))
    shutil.rmtree(synced.root / ".shiori/cache")
    synced.ok("sync")
    assert synced.read(path) == good and len(fake.texts) == 1


def test_a_symlink_below_vectors_is_not_followed(synced, tmp_path, fake):
    outside = tmp_path / "outside"
    shutil.move(synced.root / ".shiori/vectors/content", outside)
    (synced.root / ".shiori/vectors/content").symlink_to(outside)
    before = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
    synced.write("content/quests/mine.json", '{"quests": [{"id": "x", "title": "X", "summary": "y"}]}')
    result = synced.run("sync")
    assert result.code == 2 and "symlink" in result.err
    assert {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()} == before


# --- check ----------------------------------------------------------------------


def test_check_passes_after_sync_without_a_provider(synced, monkeypatch, fake):
    monkeypatch.delenv("SHIORI_PROVIDER")
    assert "up to date" in synced.ok("check").out
    assert fake.requests == []


def test_check_finds_missing_outdated_and_orphaned(synced):
    synced.quests("content/quests/new.json", new="New.")
    (synced.root / "content/quests/mine.json").unlink()
    synced.write("docs/guide.md", "# Guide\n\nHow to play.\n")
    result = synced.run("check")
    assert result.code == 1
    assert "content/quests/new.json" in result.out and "1 of 1 chunks without a vector" in result.out
    assert "content/quests/mine.json" in result.out and "orphaned" in result.out
    assert "docs/guide.md" in result.out and "outdated" in result.out
    assert "shiori sync" in result.err


def test_check_notices_a_stale_lock(synced):
    synced.write(".shiori/chunkers/quest.py", synced.read(".shiori/chunkers/quest.py") + "# x\n")
    result = synced.run("check")
    assert result.code == 1 and "chunkers.lock" in result.out


def test_vectors_ignored_by_git(repo, fake, tmp_path):
    repo.write(".shiori/.gitignore", "cache/\nvectors/\n")
    repo.ok("sync")
    assert "not committed" in repo.ok("check").out
    assert "tavern.json" in repo.ok("search", "beer barkeeper").out
    repo.commit("without vectors")
    assert "vectors" not in repo.git("ls-files", ".shiori/vectors")
    clone = repo.clone(tmp_path / "clone")
    assert "not committed" in clone.ok("check").out
    clone.ok("sync")
    assert "tavern.json" in clone.ok("search", "beer barkeeper").out


def test_no_exec_keeps_the_shards_of_scripts(synced, fake):
    before = synced.snapshot()
    synced.write(".shiori/chunkers/quest.py", "raise SystemExit('must not run')")
    assert "--no-exec" in synced.ok("sync", "--no-exec").err
    after = synced.snapshot()
    assert {k for k in after if after[k] != before[k]} == {"chunkers/quest.py"}


# --- merges -----------------------------------------------------------------------

TAVERN = "content/quests/tavern.json"
BASE = {
    "beer": "Order a beer from the barkeeper in the tavern.",
    "cards": "Win a round of cards against the sailor.",
    "rats": "Clear the cellar of rats.",
}


def branch(repo, name, **changes):
    repo.git("checkout", "-q", "-b", name, "master")
    repo.quests(TAVERN, **{**BASE, **changes})
    repo.ok("sync")
    repo.commit(name)


def test_different_quests_in_one_file_merge_cleanly(synced, fake):
    branch(synced, "one", beer="Order two beers from the barkeeper.")
    branch(synced, "two", cards="Lose a round of cards on purpose.")
    fake.forget()
    synced.git("merge", "-q", "one")
    synced.ok("check")
    before = synced.snapshot()
    synced.ok("sync")
    assert fake.requests == [] and synced.snapshot() == before


def test_the_same_quest_on_both_sides_is_repaired(synced, fake):
    branch(synced, "one", beer="Order two beers from the barkeeper.", rats="Feed the rats.")
    branch(synced, "two", beer="Order three beers from the barkeeper.")
    fake.forget()
    assert "CONFLICT" in synced.git("merge", "one", check=False)
    assert "<<<<<<<" in synced.read(f".shiori/vectors/{TAVERN}.json")
    synced.quests(TAVERN, **{**BASE, "beer": "Order two beers from the barkeeper.", "rats": "Feed the rats."})
    assert synced.run("check").code == 1
    synced.ok("sync")
    assert fake.requests == [], "both sides' vectors are still there"
    assert "<<<<<<<" not in synced.read(f".shiori/vectors/{TAVERN}.json")
    synced.ok("check")


def test_a_new_text_in_the_resolution_embeds_only_that(synced, fake):
    branch(synced, "one", beer="Order two beers.")
    branch(synced, "two", beer="Order three beers.")
    fake.forget()
    synced.git("merge", "one", check=False)
    synced.quests(TAVERN, **{**BASE, "beer": "Order five beers."})
    synced.ok("sync")
    assert fake.texts == ["Beer. Order five beers."]


def test_a_conflict_in_space_json_joins_the_providers(repo, fake, monkeypatch):
    for name, provider in (("one", "tensorx"), ("two", "nanogpt")):
        repo.git("checkout", "-q", "-b", name, "master")
        monkeypatch.setenv("SHIORI_PROVIDER", provider)
        repo.ok("sync")
        repo.commit(name)
    assert "CONFLICT" in repo.git("merge", "one", check=False)
    fake.forget()
    repo.ok("sync")
    assert fake.requests == []
    assert json.loads(repo.read(".shiori/space.json"))["providers"] == ["nanogpt", "tensorx"]
    repo.ok("check")
