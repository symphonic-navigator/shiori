# Shiori: semantic search in this repository

`shiori search "ordering a beer from the barkeeper"` finds content by meaning, in any language. Use it when you know what something is about. Use `rg` when you know the exact words.

**Searching**

- Ask in a full phrase that describes the content, not in keywords.
- `--top 10` shows more hits, `--path content/quests` narrows, `--full` returns whole payloads, `--json` is for scripts.
- The score is a similarity. If all scores are low or close together, probably nothing fits: rephrase once, then say so.
- Read the notes on stderr (`notices` and `not_searched` in JSON). They say when a file was left out, or when only words were compared.
- Questions are stored in the repository in plain text. Never put secrets or personal data into one.

**Before committing** changed content, run `shiori sync`, and commit `.shiori/` with it. `shiori check` verifies that without network.

**Merge conflict below `.shiori/`:** resolve the content first, then run `shiori sync`. It repairs the files. Never edit them by hand.

**Exit codes:** 0 success, 1 a check or evaluation failed, 2 wrong usage or configuration, 3 provider unreachable or refused, 4 a chunker failed. Every error names the next step. `shiori doctor` checks the setup.

**Setting Shiori up, or changing what is indexed:** read `shiori --agent-help setup` first.
