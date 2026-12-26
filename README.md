# Shiori

**Shiori** (栞, Japanese for "bookmark") is a command line tool for semantic search over chosen parts of a Git repository. The vectors are committed with the content, so a fresh clone can be searched without embedding it again.

```console
$ shiori search "In which quest did I order a beer from the barkeeper in the tavern?" --top 1
1. 0.602  content/quests/act1/tavern.json  quests/thirsty-work
   {"id": "thirsty-work", "title": "Thirsty Work", "summary": "Act 1, the Crooked Lantern. The hero walks up to the counter, asks the innkeeper Hobb for an ale and pays with their very first coin."}
```

- **Any file format,** through chunker scripts of a few lines that belong to your project.
- **Any provider** for the same model: one person uses TensorX, another NanoGPT, in the same repository.
- **Git-friendly:** a small change gives a small diff, and parallel branches merge.
- **Made for agents:** `shiori --agent-help` is all an agent needs, also to set it up.

**Permanent setup in Claude Code,** in the cloud and on your own machine: [docs/claude-code.md](docs/claude-code.md).

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/v0.1.0/install.sh | sh
```

That installs [uv](https://docs.astral.sh/uv/) if needed, then runs `uv tool install git+https://github.com/symphonic-navigator/shiori@v0.1.0`. Linux and macOS; Windows is untested.

## Start

Let your agent do it: *"Read `shiori --agent-help setup` and propose how to index this repository."* Or by hand:

```sh
export TENSORX_API_KEY=…      # or NANOGPT_API_KEY
shiori init                   # creates .shiori/ with a commented configuration
$EDITOR .shiori/config.toml   # say what is indexed
shiori sync                   # embeds it
shiori search "that thing with the beer in act 1"
git add .shiori && git commit
```

Run `shiori sync` before committing changed content, and `shiori check` in your CI.

> [!IMPORTANT]
> **Privacy.** Shiori stores search questions in plain text in `.shiori/queries/` and commits them by default. Everyone who can read the repository can read them, and they stay in Git's history. Set `commit = false` or `enabled = false` under `[query_cache]` to change this. Indexed texts and questions are sent to your embedding provider.

> [!WARNING]
> **Chunkers are code from the repository.** `sync`, `search`, `check`, `eval` and `chunk` run them. A malicious script could do what you can do, including reading an API key from the environment. So use Shiori only in repositories you trust, as with `npm install`. `--no-exec` uses only the built-in chunkers.

## Commands

| Command | Purpose |
|---|---|
| `shiori init` | Create `.shiori/` with a commented configuration (`--example quest-json` adds a working chunker) |
| `shiori sync` | Bring the vectors in line with the files (`--dry-run`, `--rebuild`, `--prune`) |
| `shiori search` | Search (`--top`, `--path`, `--words`, `--full`, `--json`) |
| `shiori check` | Are all vectors up to date? Needs no network and no key |
| `shiori chunk <file>` | Show what a chunker makes of a file, without embedding |
| `shiori eval` | Run the questions in `.shiori/eval.toml`, compare meaning with words |
| `shiori doctor` | Check configuration, provider, key and vector space |

Exit codes: 0 success, 1 a check or evaluation failed, 2 wrong usage or configuration, 3 provider unreachable or refused, 4 a chunker failed.

## Chunkers

A chunker decides what is searched and what a hit returns. It is one Python file in `.shiori/chunkers/`, standard library only, and runs once for all files of its source:

```python
import json, sys

for row in sys.stdin:
    file = json.loads(row)
    for quest in json.loads(file["content"])["quests"]:
        print(
            json.dumps(
                {
                    "path": file["path"],
                    "anchor": f"quests/{quest['id']}",
                    "embed": f"{quest['title']}. {quest['summary']}",
                    "payload": quest,
                }
            )
        )
```

`builtin:markdown` splits at headings, `builtin:text` cuts pieces of a given size. The full contract is in `shiori --agent-help setup`.

## Providers

Shiori needs the model Qwen3-Embedding-8B from an OpenAI-compatible provider. TensorX and NanoGPT are built in. The choice is yours, never the repository's: `SHIORI_PROVIDER`, else `~/.config/shiori/config.toml`, else the first built-in provider with a key.

- **Keys** come from `TENSORX_API_KEY` or `NANOGPT_API_KEY`. Shiori never writes them anywhere.
- **In cloud environments, prefer a network secret:** a proxy adds the key to the request, so no script in the VM can read it. Set `SHIORI_AUTH=proxy` and `SHIORI_PROVIDER`.
- **Your own provider,** in `~/.config/shiori/config.toml`:

  ```toml
  provider = "mybox"

  [providers.mybox]
  url = "https://embeddings.example.com/v1/embeddings"
  key_env = "MYBOX_API_KEY"

  [providers.mybox.models]
  qwen3-embedding-8b = "the-name-it-has-there"
  ```

Before a provider's first vectors are used, Shiori compares a few probe texts and refuses a provider that serves another model.

**Without a provider,** questions that were asked before still work. For others Shiori falls back to searching by words, and says so.

## Why the vectors are committed

Embedding everything again would cost less than a cent. But many subagents often run at once, each in a clone of its own. Without committed vectors, every one of them would send the whole content to the provider before its first search. With them, a clone asks the provider only about new questions.

If you don't want that, add `vectors/` to `.shiori/.gitignore`. Everything keeps working, and each clone builds its vectors itself.

## Merge conflicts

Branches that change different chunks merge cleanly. If both change the same chunk, its vectors conflict like the content. Resolve the content, then run `shiori sync`: it takes the usable vectors from both sides and writes the files anew.

## Example

[examples/quests](examples/quests) holds 200 invented quests with their vectors and 20 test questions. All of it is committed, so this works without a provider or key:

```sh
cd examples/quests && shiori eval
```

## Development

```sh
uv run pytest -n auto                  # everything, against a fake provider
SHIORI_LIVE=1 uv run pytest -m live    # against the real providers
uv run ruff check && uv run ruff format --check
uv run tools/set_version.py X.Y.Z      # before a release
```

The design is in [docs/spec.md](docs/spec.md), later decisions are in [docs/adr](docs/adr).

## Name and licence

There is also a [bookmark manager](https://github.com/go-shiori/shiori) called Shiori; the two have nothing to do with each other. The Python package here is called `tidesson-shiori`.

A project of Tidesson Communications. GPL-3.0-or-later, see [LICENSE](LICENSE). Your chunkers are separate programs under whatever licence you like.
