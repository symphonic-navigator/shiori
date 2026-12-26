# Shiori: Specification

*Copy of the approved specification, draft 2, 26.12.2026, by Lyra with Chris. Links into private notes are removed. Where the build deviates from a "(call)" or adds to it, `docs/adr/` says why.*

**[D]** = decided by Chris. **(call)** = Lyra's choice, may be overruled. Everything unmarked follows from these.

## 1. Intent

**Shiori** (栞, Japanese for "bookmark") is a command line tool for semantic search over chosen parts of a Git repository. The vectors are committed with the content, so a fresh clone can be searched without embedding it again.

The yardstick: in a game built on Fukuro, someone asks *"In which quest did I order a beer from the barkeeper in the tavern?"* and gets the right quest.

**Philosophy [D]:** give the human what is the human's, and the agent what is the agent's. The agent does the legwork, the human says yes or no.

## 2. Goals

1. **Committed vectors [D].** Work done in one clone is available in all others.
2. **No model inference in the VM [D].** An upstream provider embeds.
3. **As few provider calls as possible [D].**
4. **The model is the identity, the provider is interchangeable [D].** One person uses TensorX, another NanoGPT, in the same repository.
5. **Any file format [D],** through very simple chunker scripts that belong to the project.
6. **Git-friendly files [D].** A small change gives a small diff; merges don't hurt.
7. **Agents can set it up alone [D],** guided by `--agent-help`, with the human approving the plan.
8. **One-line install [D],** pinned to a version.

### Why the vectors are committed [D]

Embedding everything again would cost less than a cent. Chris commits the vectors anyway, because many subagents often run at once, each in a clone of its own. Without committed vectors every one of them would send the whole content to the provider before its first search. With them, a clone asks the provider only about new questions.

The README and `--agent-help` give this reason wherever they explain how to switch it off (section 7).

## 3. Non-goals and anti-goals

**Non-goals:** a vector database, local embedding models, a server, a GUI, reranking, generated answers, searching several repositories at once, chunkers from outside the repository.

**No MCP server [D].** Every coding agent has a shell. A CLI needs no tool definitions in the context and no process per session, and it works with pipes. MCP would help only where there is no shell, and there the repository is missing too.

**Anti-goals** (failed, even if it works):

- Search silently returns outdated or incomplete results.
- A sync without content changes produces a diff.
- An agent needs trial and error because an error message doesn't name the next step.
- A repository's configuration can direct someone's API key to another address.

## 4. Layout in a repository

```text
.shiori/
  config.toml        what is indexed, with which model and chunkers
  space.json         the vector space: model, dimensions, probes (section 7)
  chunkers/          chunker scripts
  chunkers.lock      hashes of the scripts and built-in chunker versions [D]
  eval.toml          optional: test questions with expected hits
  vectors/           one shard per source file, mirroring the repository [D]
    content/quests/tavern.json.json
  queries/           query cache, one file per question [D]
  cache/             local only
  .gitignore         ignores cache/
  .gitattributes     vectors/ and queries/: LF, no text diff, marked as generated
```

A shard's name is the source path plus `.json`. The `-diff` attribute keeps vectors out of `git diff`, which still names the changed files.

## 5. Configuration

TOML, because Python reads it without a dependency and it allows comments (call).

```toml
version = 1

[model]
id = "qwen3-embedding-8b"
dimensions = 1024
query_instruction = "Given a question about this project, retrieve the passages that answer it"

[query_cache]
enabled = true    # keep the vectors of questions
commit = true     # share them through Git; false keeps them local
limit = 500

[[source]]
paths = ["content/quests/**/*.json"]
chunker = "quest.py"

[[source]]
paths = ["docs/**/*.md"]
exclude = ["docs/archive/**"]
chunker = "builtin:markdown"

[[source]]
paths = ["notes/**/*.txt"]
chunker = "builtin:text"
size = 400
pre_roll = 50
post_roll = 50
```

- Each source maps paths and file types to a chunker **[D]**. The first matching source wins.
- Files ignored by Git, symlinks, binary files and `.shiori/` itself are never indexed. A matching file that isn't valid UTF-8 is reported.
- **The provider is never set here.** It is each user's choice (section 8).

## 6. Chunking

### Scripts [D]

A chunker is **one very simple Python file** in `.shiori/chunkers/`. It runs as its own process, once for all files of its source. Its licence is the project's business.

- **Input,** one JSON object per line and file: `{"path": "content/quests/tavern.json", "content": "…"}`. Shiori decodes UTF-8 and turns line endings into LF.
- **Output,** one JSON object per line and chunk:

| Field | Required | Meaning |
|---|---|---|
| `path` | yes | The file the chunk comes from |
| `embed` | yes | The text that is embedded and searched |
| `payload` | yes | What a hit returns: a string or any JSON |
| `anchor` | yes | A stable place, unique within the file, such as `quests/beer-run` |
| `line` | no | Line number, a hint only |

A complete chunker:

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

Rules:

- **Only files in `.shiori/chunkers/` [D].** No URLs, packages, symlinks or paths elsewhere. Only the standard library, no imports of other project files. So one hash covers all of a chunker's code.
- A chunker works from its input alone. It doesn't read other files and doesn't use the network. Shiori states this rule but can't enforce it.
- **Anchors use the content's own IDs, not positions in a list,** wherever IDs exist.
- The same input gives the same output.
- For one unusable file it prints `{"path": "…", "error": "…"}`. That file keeps its old shard and is reported.
- If the process fails, prints something invalid, repeats an anchor or takes more than 60 seconds, Shiori runs the files one by one to name the culprit.
- A file without output has nothing to search. That is valid.

### Built-in chunkers

- `builtin:text` is the plain default **[D]**: pieces of about `size` tokens with pre-roll and post-roll, cut at paragraph ends where possible. The anchor is the piece's number.
- `builtin:markdown` splits at headings first, then like `text`. The anchor is the heading path, with a number for repeated headings. (call)

Tokens are estimated as characters divided by four, which avoids a tokenizer dependency (call). A chunk above the model's input limit is an error, never a silent cut.

### `chunkers.lock`

One line per chunker in use, sorted: its name and the hash of its file, or the version of a built-in one. `sync` writes it. When a hash differs, `sync` says which script changed and how many texts are affected. The hashes stand here and not in each shard, so a changed comment in a script doesn't touch hundreds of files.

## 7. Vectors

### The vector space

A vector is only comparable within one space: **model, dimensions and document preparation**.

- **Default: Qwen3-Embedding-8B, cut to 1024 dimensions** (call). It has 4096 and supports shortening ([model card](https://github.com/QwenLM/Qwen3-Embedding)).
- **Shiori shortens and normalises itself.** It asks for the full vector, takes the first 1024 values and scales to length 1. So it doesn't depend on a provider's `dimensions` option.
- Questions get the model's instruction prefix, documents do not. The prefix format belongs to the model's entry in Shiori's registry.
- Changing the model or dimensions means embedding everything again: `shiori sync --rebuild`. It shows the number of tokens first and needs `--yes` without a terminal.

`space.json` records the space, three short probe texts with their vectors, and the providers already verified.

- `sync` compares a provider's probes before it writes that provider's first vectors, then adds it to the list. So a fresh clone needs no probes.
- Below the threshold it refuses, and says that this provider's model differs. This catches wrong model names and truncation. Slightly different quantisation passes, which is fine for search.
- The threshold starts at a cosine similarity of 0.99. Build step 1 measures the real value between TensorX and NanoGPT and sets it.

### Shard format [D]

JSON, float16 (little-endian), Base64, one block per chunk.

```json
{
  "format": 1,
  "space": "qwen3-embedding-8b/1024",
  "chunks": [
    {
      "anchor": "quests/beer-run",
      "hash": "sha256:…",
      "provider": "tensorx",
      "vector": "…"
    }
  ]
}
```

- **Deterministic [D]:** fixed key order, two-space indent, LF, final newline, no timestamps.
- `hash` is the hash of the chunk's `embed` text **[D]**. It alone decides whether a chunk is embedded again.
- `provider` says who computed the vector **[D]**. It changes only when the vector does.
- Chunks stand in source order, which gives their index.
- **No file hash in the shard.** It would make every parallel edit of a file conflict. Freshness is decided by comparing the chunker's output with the shard (section 9).
- **No line numbers and no payloads (call).** Line numbers would change below every inserted line, payloads would duplicate the content. Search gets both fresh from the chunker.

### Not committing the vectors [D]

Add `vectors/` to `.shiori/.gitignore`. Everything keeps working, and each clone builds its vectors itself. `check` then says that vectors are not committed, and succeeds. The documentation gives the reason against it from section 2.

### Size

Measured with random vectors, 5,000 chunks at 1024 dimensions: 13.7 MB in the working tree, about 10 MB to clone, 0.1 s to load and compare. Each edited chunk adds about 3 KB to Git's history. No vector database is needed **[D]**.

## 8. Providers and keys

Any OpenAI-compatible `/embeddings` endpoint works. TensorX and NanoGPT are built in, with each provider's own name for the model.

- **Choice of provider:** `SHIORI_PROVIDER`, else the user's `~/.config/shiori/config.toml`, else the first built-in provider with a key.
- **Keys** come from the environment: `TENSORX_API_KEY`, `NANOGPT_API_KEY`. They are never written to a file or a log.
- **Network secrets [D].** In a Claude cloud environment, a proxy adds the key to the request. `SHIORI_AUTH=proxy` makes Shiori send no `Authorization` header. `SHIORI_PROVIDER` is then required, because no key shows which provider to use. The error message says so.
- `HTTPS_PROXY` and `SSL_CERT_FILE` are respected.
- **Provider addresses come only from Shiori or the user's own configuration, never from the repository.** Otherwise a cloned repository could send the user's key elsewhere.
- **Requests** go in batches, a few at once. On 429 and 5xx Shiori waits and retries, with a limit.

## 9. Sync

`shiori sync` brings the shards in line with the files. **Hashes decide [D].**

1. List the source files and run the chunkers. For 1,000 files that takes well under a second.
2. Compare anchors and hashes with the shards.
3. For each unknown hash, look in **all** shards and the local cache. If it is known, reuse the vector.
4. Embed the rest. Finished batches go to the local cache at once, so an aborted sync resumes.
5. Write changed shards, each through a temporary file and a rename. Remove orphaned ones, and the oldest questions above the limit.

- Moved and renamed files cost nothing **[D]**.
- If one hash has two vectors, the file's own shard wins, then the smaller bytes.
- More than 20% orphans (and at least 10) look like a mistyped pattern. `sync` stops and asks for `--prune`.
- **Local cache:** one SQLite file, safe for parallel use. A lock allows one sync at a time per clone.

**Merges.** Tested: two branches that change different chunks of a file, even neighbours, merge cleanly. If both change the same chunk, the shard conflicts like its source. The person or agent resolves the source, then runs `shiori sync`. It takes the usable vectors from both sides and writes the shard anew. The same goes for conflicts in `queries/`.

**`shiori check`** needs no network and no key. It runs the chunkers and fails when a chunk has no vector, or a shard is outdated or orphaned. It belongs into CI, which is the only guarantee: Git hooks aren't cloned.

## 10. Search

```text
shiori search "ordering a beer from the barkeeper" --top 5 --path content/quests --json
```

1. Run the chunkers and compare with the shards. Changed chunks are embedded; their vectors go to the local cache. **Search never changes shards** (call).
2. Look up the question in the query cache, else embed it.
3. Compare with all vectors, rank, and return path, anchor, line, score and payload.

- **A payload is cut at about 300 tokens** and marked as cut. `--full` returns everything.
- Scores are always shown, so that weak hits look weak.
- If changed chunks can't be embedded, search still answers and **names the files not searched by meaning**.
- **Without a provider,** a cached question still works. For others, Shiori falls back to word search (BM25 over the `embed` texts) and says so clearly. `--words` asks for it directly. (call)
- Output for humans is short text, for agents `--json` with a stable, versioned schema.

### Query cache [D]

On and committed by default. A question that one clone has asked is free for all others once it is merged.

- **Normalised [D]:** Unicode NFC, trimmed and collapsed whitespace, lower case. The normalised text is also what gets embedded.
- **One file per question,** named after the hash of vector space, instruction and normalised text. It holds the question in plain text, its date, the provider and the vector. Parallel clones therefore add files instead of changing a shared one.
- **Limit 500 [D],** about 1.4 MB. `sync` removes the oldest by date. "Last used" would mean rewriting a file on every search (call).
- A search only adds a file. It gets shared with the next commit.
- `commit = false` keeps questions in the local cache, `enabled = false` stores none.

**Privacy notice [D],** in the README, in `--agent-help setup` and printed by `init`: *"Shiori stores search questions in plain text in `.shiori/queries/` and commits them by default. Everyone who can read the repository can read them, and they stay in Git's history. Set `commit = false` or `enabled = false` under `[query_cache]` to change this. Indexed texts and questions are sent to your embedding provider."*

## 11. Commands

| Command | Purpose |
|---|---|
| `shiori init` | Create `.shiori/` with a commented configuration (`--example quest-json` adds a working chunker) |
| `shiori sync` | Update shards (`--dry-run`, `--rebuild`, `--prune`) |
| `shiori search` | Search |
| `shiori check` | Are all shards up to date? |
| `shiori chunk <file>` | Show what a chunker makes of a file, without embedding |
| `shiori eval` | Run the questions in `eval.toml`, compare meaning with words |
| `shiori doctor` | Check configuration, provider, key and vector space |
| `--help` | For humans: commands and flags |
| `--agent-help` | For agents: section 12 |

**Exit codes:** 0 success, 1 a check or evaluation failed, 2 wrong usage or configuration, 3 provider unreachable or refused, 4 a chunker failed.

Every error says what happened, where, and the next step.

## 12. Help for agents [D]

Markdown that a model without prior knowledge of Shiori can follow. Two levels, to save context:

**`shiori --agent-help`**, at most about 600 tokens, for daily use: how to search well, `sync` before committing, merge conflicts, exit codes, and a pointer to the setup page.

**`shiori --agent-help setup`** is a procedure:

1. **Look at the files first.** Which formats, which IDs, what will people ask about?
2. **Propose** directories, chunkers, and what is embedded and returned, with one real example per format. Mention the privacy notice, and that vectors are committed and why.
3. **Wait for the human's yes.**
4. Write the configuration and chunkers. Check them with `shiori chunk`.
5. Write a few test questions into `eval.toml`, ideally asked by the human.
6. Sync, evaluate, and **show the human a test search**.
7. Offer the CI check and the permanent setup in Claude Code (section 14), and add a short note to the project's `CLAUDE.md` or `AGENTS.md`: search with `shiori search`, run `shiori sync` before committing.

It also holds the chunker contract, the example from section 6 and good practice:

- **Keep chunkers very simple [D],** ideally under 30 lines. If one gets complicated, the content format probably lacks a summary or an ID.
- Embed a summary in plain language, return the whole thing. "A beer, please" says too little.
- Context such as act, place and characters belongs into the content's own summary.

The text ships with the tool, so it always fits the installed version.

## 13. Safety

- **Chunkers are code from the repository.** `sync`, `search`, `check` and `chunk` run them. A malicious script could do what the user can do, including reading an API key from the environment. So: use Shiori only in repositories you trust, as with `npm install`. README and `--agent-help setup` say this.
- With network secrets the key never enters the VM, so scripts can't read it. The README recommends this for cloud environments.
- `--no-exec` uses only built-in chunkers.
- Paths in a configuration can't lead outside the repository.

## 14. Technology and release

- **Python 3.12 or newer, managed with uv [D].** Dependencies: numpy and httpx, both imported only when needed.
- Works on Linux and macOS. Windows is untested in v1 (call).
- **Install [D]:** `uv tool install git+https://github.com/symphonic-navigator/shiori@vX.Y.Z`. A short `install.sh` for curl installs uv if needed, then does the same. Repository and tags must be public, so that any cloud VM can install it.
- **Name [D]:** Shiori, command `shiori`. A [bookmark manager](https://github.com/go-shiori/shiori) has the same name; the README mentions it. The Python package is called `tidesson-shiori`, because `shiori` is taken on PyPI (call).
- **Versions [D]:** semantic versioning with Git tags. Shard format and configuration have versions of their own. Shiori refuses newer ones with a clear message.
- **Licence:** GPL-3.0-or-later. Chunkers are separate programs and not affected **[D]**.
- README, code and documentation in English. Decisions go into `docs/adr/`.

### Permanent setup in Claude Code [D]

The documentation shows how Shiori becomes a fixed part of a cloud environment and of the Claude Code CLI, with scripts to copy. It lives in `docs/claude-code.md`, linked near the top of the README. The scripts are real files in `integrations/claude-code/`, covered by tests, and each release puts its own version into them.

**Cloud environment.** Three settings in the environment's dialog at claude.ai/code:

1. **Setup script.** It runs before Claude starts, and its result is cached for later sessions.

   ```bash
   #!/bin/bash
   set -o pipefail
   curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/vX.Y.Z/install.sh | sh \
     || echo "Shiori could not be installed"
   ```

   It must end with success, because a failing setup script can keep the session from starting. So `install.sh` itself reports errors, and the caller carries on.

2. **Network secret.** Type Bearer, host `api.tensorx.ai` or `api.nano-gpt.com`. Hosts of network secrets need no entry in the list of allowed domains.

3. **Environment variables.**

   ```text
   SHIORI_PROVIDER=tensorx
   SHIORI_AUTH=proxy
   ```

**Claude Code CLI on one's own machine.** Once per machine: the same `curl` line, then the provider's key in the shell's environment. Shiori is then available in every project.

**For everyone who works in a repository.** A `SessionStart` hook in the project's `.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup|resume",
        "hooks": [
          {
            "type": "command",
            "command": "sh \"$CLAUDE_PROJECT_DIR\"/.claude/hooks/ensure-shiori.sh",
            "timeout": 120
          }
        ]
      }
    ]
  }
}
```

`ensure-shiori.sh` does nothing when the expected version is there. If not:

- **In a cloud session** (`CLAUDE_CODE_REMOTE=true`) it installs it.
- **On someone's own machine** it installs nothing. It prints one sentence with the install command, which Claude sees and can pass on.

It always ends with success, and its output stays at one line.

**What the documentation must say:**

- **The setup script is the recommended way in the cloud.** Repository hooks don't run in the cloud threads of Claude Code projects, nor in sessions with several repositories ([Claude Code docs](https://code.claude.com/docs/en/cloud-environments)). The hook is an addition.
- How to allow `shiori` commands in the project's permission settings, so that Claude doesn't ask each time.
- The note for `CLAUDE.md` from section 12, ready to copy.
- How to check it: `shiori doctor` in a new session.
- How to update: change the version in the setup script or hook.

`shiori --agent-help setup` points to this page, so that an agent can offer the hook, the permissions and the note. Settings of a cloud environment stay with the human.

## 15. Tests and acceptance

Test-first. A deterministic fake provider covers everything without network. Tests against real providers are separate.

1. **The beer.** In an example repository of at least 200 quests, the question from section 1 finds the quest, asked in English and in German. Over 20 questions, search by meaning finds more than `--words`.
2. **Fresh clone.** Cloning and searching embeds the question and nothing else. A cached question makes no request at all.
3. **Quiet sync.** A second sync changes no byte.
4. **Small diff.** Changing one quest text changes one chunk block.
5. **Script change.** A changed comment in a chunker changes only `chunkers.lock`.
6. **Move.** Moving a file embeds nothing.
7. **Merge.** Two branches change different quests in the same file: clean merge, and nothing is embedded again. The same quest on both: `sync` repairs the shard after the source is resolved.
8. **Parallel questions.** Two branches with different new questions merge cleanly.
9. **Two providers.** Shards made with one are searchable with the other. A different model is refused.
10. **No network.** Search answers by words and says so.
11. **Vectors ignored by Git.** Search, sync and `check` still work.
12. **Outside chunker.** A path outside `.shiori/chunkers/`, a URL and a symlink are refused.
13. **Many files.** 1,000 small files are chunked in under a second, with one process.
14. **Permanent setup.** `ensure-shiori.sh` installs in a simulated cloud session, only prints a line locally, does nothing when Shiori is there, and always ends with success. The setup script does too, even when the download fails.

By hand after the build: a new cloud session with the documented settings answers `shiori doctor` without further steps. And an agent that knows only `shiori --agent-help` sets up a new repository with an unknown format, with a human saying yes.

## 16. Order of building

**Before the start:** the build environment can reach `api.tensorx.ai` and `api.nano-gpt.com` and has network secrets for both.

**Single shot:**

1. One real call to each provider: address, model name, agreement of the vectors, speed. NanoGPT lists `qwen/qwen3-embedding-8b`. TensorX's name for it is still to be confirmed.
2. Configuration, chunkers, `chunk`
3. Shards, `sync` and `check`, against the fake provider
4. Providers, probes, `doctor`
5. Search, query cache, word search, `eval`
6. Both levels of `--agent-help`, README with privacy notice, `install.sh`, `docs/claude-code.md` with its scripts, ADRs

**Afterwards, as separate steps:**

- A pre-commit hook. It must read and write through Git's index and handle partly staged files.
- Tags set by GitHub on merging a release. Until then Chris sets them.
- Ranking that combines words and meaning, which helps with names.
- `shiori watch`, if anyone misses it. `search` and `sync` already notice every change.

## 17. Repository

[github.com/symphonic-navigator/shiori](https://github.com/symphonic-navigator/shiori), public, default branch `master`, GPL-3.0. The build keeps a copy of this specification in `docs/spec.md`.

No open questions.
