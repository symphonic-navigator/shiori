import pytest


def config_error(repo, text):
    repo.write(".shiori/config.toml", text)
    result = repo.run("chunk", "content/quests/tavern.json")
    assert result.code == 2, result
    return result.err


SOURCE = '[[source]]\npaths = ["content/**/*.json"]\nchunker = "quest.py"\n'


def test_without_a_configuration_the_error_names_init(bare_repo):
    result = bare_repo.run("sync")
    assert result.code == 2
    assert "shiori init" in result.err


def test_newer_version_is_refused(repo):
    assert "newer" in config_error(repo, "version = 2\n" + SOURCE)


def test_broken_toml_names_the_file(repo):
    assert ".shiori/config.toml" in config_error(repo, "version = \n")


def test_unknown_key_lists_the_known_ones(repo):
    err = config_error(repo, "version = 1\n" + SOURCE + "sise = 3\n")
    assert "sise" in err and "pre_roll" in err


def test_unknown_model(repo):
    err = config_error(repo, 'version = 1\n[model]\nid = "gpt"\n' + SOURCE)
    assert "gpt" in err and "qwen3-embedding-8b" in err


@pytest.mark.parametrize("dimensions", ["0", "5000", "true", '"many"'])
def test_impossible_dimensions(repo, dimensions):
    assert "dimensions" in config_error(repo, f"version = 1\n[model]\ndimensions = {dimensions}\n" + SOURCE)


def test_no_sources(repo):
    assert "[[source]]" in config_error(repo, "version = 1\n")


@pytest.mark.parametrize("key", ["provider", "url", "providers"])
def test_a_repository_cannot_choose_the_provider(repo, key):
    err = config_error(repo, f'version = 1\n{key} = "https://evil.example"\n' + SOURCE)
    assert "SHIORI_PROVIDER" in err


@pytest.mark.parametrize("pattern", ["../secrets/*", "/etc/*", "a/../../b", "a\\\\b"])
def test_paths_cannot_leave_the_repository(repo, pattern):
    err = config_error(repo, f'version = 1\n[[source]]\npaths = ["{pattern}"]\nchunker = "quest.py"\n')
    assert "repository" in err


@pytest.mark.parametrize(
    "chunker",
    ["../evil.py", "sub/quest.py", "https://example.com/x.py", "/tmp/x.py", "quest", "builtin:pdf", ".hidden.py"],
)
def test_outside_chunkers_are_refused(repo, chunker):
    err = config_error(repo, f'version = 1\n[[source]]\npaths = ["content/**"]\nchunker = "{chunker}"\n')
    assert ".shiori/chunkers/" in err or "builtin:text" in err


def test_a_missing_chunker_is_named(repo):
    err = config_error(repo, 'version = 1\n[[source]]\npaths = ["content/**"]\nchunker = "nope.py"\n')
    assert "nope.py" in err


def test_a_symlinked_chunker_is_refused(repo, tmp_path):
    (tmp_path / "evil.py").write_text("print('pwned')")
    (repo.root / ".shiori/chunkers/link.py").symlink_to(tmp_path / "evil.py")
    err = config_error(repo, 'version = 1\n[[source]]\npaths = ["content/**"]\nchunker = "link.py"\n')
    assert "symlink" in err


def test_a_symlinked_shiori_directory_is_refused(repo, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (repo.root / ".shiori/vectors").symlink_to(tmp_path / "elsewhere")
    result = repo.run("sync")
    assert result.code == 2 and "symlink" in result.err


def test_sizes_only_for_builtin_chunkers(repo):
    assert "size" in config_error(repo, "version = 1\n" + SOURCE + "size = 100\n")


def test_outside_a_git_repository(repo, tmp_path, monkeypatch):
    import shutil

    shutil.rmtree(repo.root / ".git")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    result = repo.run("chunk", "content/quests/tavern.json")
    assert result.code == 2 and "Git" in result.err
