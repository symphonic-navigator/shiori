# Setting up Shiori in a repository

Shiori embeds texts from the repository with a provider and commits the vectors, so that every clone can search by meaning. You do the legwork, the human says yes or no.

## Procedure

1. **Look at the files first.** Which formats are there, which IDs, and what will people ask about?
2. **Propose a plan** to the human: which directories, which chunker for each format, and for each format one real example of what is embedded and what a hit returns. Mention the privacy notice below, and that vectors are committed and why.
3. **Wait for the human's yes.** Don't create anything before.
4. Run `shiori init`, then write the `[[source]]` entries in `.shiori/config.toml` and the chunkers in `.shiori/chunkers/`. Check each format with `shiori chunk <file>`.
5. Write a few test questions into `.shiori/eval.toml`. Ideally the human asks them, in their own words.
6. Run `shiori doctor`, `shiori sync` and `shiori eval`. **Show the human a test search** and the result of the evaluation.
7. Offer what makes it permanent: `shiori check` in the CI, and the setup for Claude Code (hook, permissions) from https://github.com/symphonic-navigator/shiori/blob/master/docs/claude-code.md (`docs/claude-code.md`). Settings of a cloud environment stay with the human. Add this note to the project's `CLAUDE.md` or `AGENTS.md`:

   > Search the content by meaning with `shiori search "…"`; see `shiori --agent-help`. Run `shiori sync` before committing changed content.

**Privacy notice, tell the human:** "@PRIVACY@"

**Why vectors are committed:** many subagents often run at once, each in a clone of its own. Without committed vectors, every one of them would send the whole content to the provider before its first search. Someone who doesn't want that adds `vectors/` to `.shiori/.gitignore`; then each clone builds its own.

**Chunkers are code.** `sync`, `search`, `check`, `eval` and `chunk` run the scripts in `.shiori/chunkers/` with the user's rights. Use Shiori only in repositories you trust. `--no-exec` uses only built-in chunkers.

## Provider

Each user chooses their own, never in the repository. Either a key (`TENSORX_API_KEY` or `NANOGPT_API_KEY`), or in a cloud environment with network secrets `SHIORI_AUTH=proxy` and `SHIORI_PROVIDER=tensorx` or `nanogpt`. Never ask the human to paste a key into the chat.

## Configuration

```toml
version = 1

[model]
id = "qwen3-embedding-8b"
dimensions = 1024
query_instruction = "Given a question about this project, retrieve the passages that answer it"

[[source]]                       # the first matching source wins
paths = ["content/quests/**/*.json"]
chunker = "quest.py"             # .shiori/chunkers/quest.py

[[source]]
paths = ["docs/**/*.md"]
exclude = ["docs/archive/**"]
chunker = "builtin:markdown"     # splits at headings

[[source]]
paths = ["notes/**/*.txt"]
chunker = "builtin:text"         # pieces of about `size` tokens
size = 400
pre_roll = 50
post_roll = 50
```

Name what people ask about in `query_instruction`, for example "a question about a role-playing game". `shiori init --example quest-json` creates a working chunker.

## Chunkers

One Python file in `.shiori/chunkers/`, standard library only. It gets all files of its source on standard input, one JSON object per line: `{"path": "…", "content": "…"}`. It prints one JSON object per line and chunk:

| Field | Required | Meaning |
|---|---|---|
| `path` | yes | the file the chunk comes from, as given |
| `anchor` | yes | a stable place, unique within the file |
| `embed` | yes | the text that is embedded and searched |
| `payload` | yes | what a hit returns: a string or any JSON |
| `line` | no | line number, a hint only |

```python
@EXAMPLE@
```

- **Keep it very simple,** ideally under 30 lines. If it gets complicated, the content format probably lacks a summary or an ID. Say so.
- **Embed a summary in plain language, return the whole thing.** "A beer, please" says too little to be found.
- Context such as act, place and characters belongs into the content's own summary.
- Anchors use the content's own IDs, not positions in a list.
- Work from the input alone: no other files, no network, the same output every time.
- For a file that can't be used, print `{"path": "…", "error": "why"}`. It is reported and keeps its old vectors.

## Test questions

```toml
# .shiori/eval.toml
top = 5            # the expected hit must be among the first five
# minimum = 9      # accept known misses: how many questions must succeed

[[question]]
ask = "Where did I order a beer?"
expect = "content/quests/tavern.json#quests/beer-run"   # path, path#anchor, or a list
```

If a question misses, look at `shiori chunk <file>` and improve the content's summary or the `embed` text. Don't bend the question.
