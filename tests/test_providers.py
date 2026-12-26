import json
import os
from pathlib import Path

import pytest
from conftest import point

from shiori import sync as sync_module


def user_config(text):
    path = Path(os.environ["XDG_CONFIG_HOME"]) / "shiori/config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def by_key(monkeypatch, fake):
    """No choice of provider and no proxy: the key decides."""
    monkeypatch.delenv("SHIORI_PROVIDER")
    monkeypatch.delenv("SHIORI_AUTH")
    return fake


def test_the_proxy_gets_no_authorization_header(repo, fake):
    repo.ok("sync")
    assert {r["auth"] for r in fake.requests} == {None}


def test_a_key_in_the_environment_chooses_the_provider(repo, by_key, monkeypatch):
    monkeypatch.setenv("NANOGPT_API_KEY", "k-123")
    repo.ok("sync")
    assert {(r["provider"], r["auth"]) for r in by_key.requests} == {("nanogpt", "Bearer k-123")}


def test_the_environment_wins_over_the_users_file(repo, by_key, monkeypatch):
    monkeypatch.setenv("TENSORX_API_KEY", "a")
    monkeypatch.setenv("NANOGPT_API_KEY", "b")
    user_config('provider = "nanogpt"\n')
    repo.ok("sync")
    assert {r["provider"] for r in by_key.requests} == {"nanogpt"}
    by_key.forget()
    monkeypatch.setenv("SHIORI_PROVIDER", "tensorx")
    repo.ok("sync", "--rebuild", "--yes")
    assert {r["provider"] for r in by_key.requests} == {"tensorx"}


def test_proxy_without_a_provider_says_what_is_missing(repo, fake, monkeypatch):
    monkeypatch.delenv("SHIORI_PROVIDER")
    result = repo.run("sync")
    assert result.code == 3 and "SHIORI_PROVIDER" in result.err


def test_no_key_names_the_variables(repo, by_key):
    result = repo.run("sync")
    assert result.code == 3 and "TENSORX_API_KEY" in result.err and "NANOGPT_API_KEY" in result.err


@pytest.mark.parametrize(("name", "value"), [("SHIORI_AUTH", "yes"), ("SHIORI_PROVIDER", "openai")])
def test_wrong_settings(repo, fake, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    result = repo.run("sync")
    assert result.code == 2 and value in result.err


def test_a_provider_of_the_users_own(repo, by_key, monkeypatch):
    user_config(
        f'provider = "mybox"\n[providers.mybox]\nurl = "{by_key.url("tensorx")}"\nkey_env = "MYBOX_KEY"\n'
        '[providers.mybox.models]\nqwen3-embedding-8b = "qwen-big"\n'
    )
    monkeypatch.setenv("MYBOX_KEY", "mine")
    repo.ok("sync")
    assert {(r["model"], r["auth"]) for r in by_key.requests} == {("qwen-big", "Bearer mine")}
    chunk = json.loads(repo.read(".shiori/vectors/content/quests/mine.json.json"))["chunks"][0]
    assert chunk["provider"] == "mybox"
    listed = json.loads(repo.read(".shiori/space.json"))["providers"]
    assert listed[0].startswith("mybox#") and "127.0.0.1" not in listed[0]


def test_plain_http_is_only_for_localhost(repo, by_key):
    user_config('provider = "x"\n[providers.x]\nurl = "http://example.com/v1/embeddings"\n')
    result = repo.run("sync")
    assert result.code == 2 and "https" in result.err


@pytest.mark.parametrize("status", [429, 500, 503])
def test_temporary_failures_are_retried(repo, fake, status):
    fake.failures = [(status, {}), (status, {"Retry-After": "0"})]
    repo.ok("sync")


def test_retries_have_a_limit(repo, fake):
    fake.fail_after = 0
    result = repo.run("sync")
    assert result.code == 3 and "out of order" in result.err and len(fake.requests) < 10


def test_a_refused_key_is_not_retried_and_not_shown(repo, by_key, monkeypatch):
    monkeypatch.setenv("TENSORX_API_KEY", "k-secret")
    by_key.failures = [(401, {})]
    result = repo.run("sync")
    assert result.code == 3 and "TENSORX_API_KEY" in result.err
    assert "k-secret" not in result.err + result.out and len(by_key.requests) == 1


def test_unreachable(repo, fake, monkeypatch):
    point(monkeypatch, "tensorx", "http://127.0.0.1:9/embeddings")
    result = repo.run("sync")
    assert result.code == 3 and "127.0.0.1" in result.err


def test_the_text_a_provider_refuses_is_named(repo, fake, monkeypatch):
    fake.reject = "sailor"
    result = repo.run("sync")
    assert result.code == 3 and "sailor" in result.err and "input too long" in result.err


def test_wrong_vector_length_is_refused(repo, fake):
    fake.dimensions = 1000
    result = repo.run("sync")
    assert result.code == 3 and "1000" in result.err and "4096" in result.err


def test_batches(repo, fake, monkeypatch):
    monkeypatch.setattr(sync_module, "BATCH_TEXTS", 4)
    repo.ok("sync")
    assert sorted(len(r["texts"]) for r in fake.requests) == [2, 3, 4]


def test_the_second_provider_is_checked_once(synced, fake, monkeypatch):
    monkeypatch.setenv("SHIORI_PROVIDER", "nanogpt")
    synced.quests("content/quests/new.json", new="Something new.")
    synced.ok("sync")
    assert json.loads(synced.read(".shiori/space.json"))["providers"] == ["nanogpt", "tensorx"]
    assert [len(r["texts"]) for r in fake.requests] == [3, 1]
    fake.forget()
    synced.quests("content/quests/new.json", new="Something else.")
    synced.ok("sync")
    assert [len(r["texts"]) for r in fake.requests] == [1]
    assert "beer" in synced.ok("search", "order a beer from the barkeeper").out


def test_a_different_model_is_refused(synced, fake, monkeypatch):
    monkeypatch.setenv("SHIORI_PROVIDER", "nanogpt")
    fake.behaviour["nanogpt"] = {"model": "other"}
    before = synced.snapshot()
    synced.quests("content/quests/new.json", new="Something new.")
    result = synced.run("sync")
    assert result.code == 3 and "differs" in result.err and "nanogpt" in result.err
    assert synced.snapshot() == before
    refused = synced.run("search", "a new question")
    assert refused.code == 3 and "differs" in refused.err


def test_doctor(synced, fake):
    result = synced.ok("doctor")
    assert "tensorx" in result.out and "proxy" in result.out and "1.000" in result.out


def test_doctor_without_a_repository(bare_repo, fake):
    result = bare_repo.ok("doctor")
    assert "shiori init" in result.out and "tensorx" in result.out


def test_doctor_reports_failures(synced, fake):
    fake.behaviour["tensorx"] = {"model": "other"}
    result = synced.run("doctor")
    assert result.code == 3 and "differs" in result.out


def test_doctor_without_a_provider(synced, by_key):
    result = synced.run("doctor")
    assert result.code == 3 and "TENSORX_API_KEY" in result.out
