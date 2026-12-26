# 3. Details the specification left open

26.12.2026. Choices made while building, each with its reason. None changes a decision marked [D].

- **Search checks a new provider too.** Section 7 has only `sync` compare the probes. A search with a wrong model would return confident nonsense, so the first question to a provider that `space.json` doesn't list carries the probes along, in the same request. The result is kept in the local cache; `space.json` stays as it is.
- **A user's own provider is recorded with a fingerprint** of its address and model names, such as `mybox#1f0c…`. Two people may use the same name for different servers.
- **An unusable file gives exit code 4 in `sync` and 1 in `check`.** The rest is synced, the file keeps its shard. Otherwise a broken file would stay unnoticed.
- **`check` also fails on a stale `chunkers.lock`,** because the next `sync` would change it. So a passing `check` means that `sync` has nothing to do.
- **`minimum` in `eval.toml`** accepts known misses. Without it one hard question would keep the evaluation red forever, and people would bend the question instead.
- **Chunkers run without other packages, without variables ending in `_API_KEY`, and in an empty directory.** This finds hidden dependencies early. It is no sandbox, and the documentation doesn't claim one.
- **A question's date is only a day.** Clones that ask the same question on the same day then often write the same bytes.
- **`builtin:text` returns a piece without its rolls.** They help the search, but would repeat the neighbours in the answer.
- **`builtin:markdown` knows `#` headings,** not underlined ones. It embeds the heading path with each piece.
- **A search waits less than a sync:** two attempts instead of four, before it falls back to words.
