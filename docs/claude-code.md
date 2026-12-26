# Shiori as a fixed part of Claude Code

Pick what applies. The files shown here are in [integrations/claude-code](../integrations/claude-code).

| Where | What to do |
|---|---|
| Claude Code in the cloud | [Cloud environment](#cloud-environment): setup script, network secret, variables |
| Claude Code on your own machine | [Your own machine](#your-own-machine): install once, set a key |
| Everyone who works in a repository | [In the repository](#in-the-repository): permissions, a note, optionally a hook |

## Cloud environment

Three settings in the environment's dialog at [claude.ai/code](https://claude.ai/code). This is the recommended way in the cloud, because hooks of a repository don't run everywhere there (see [below](#in-the-repository)).

**1. Setup script.** It runs before Claude starts, and its result is cached for later sessions.

```bash
#!/bin/bash
set -o pipefail
curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/v0.1.0/install.sh | sh \
  || echo "Shiori could not be installed"
```

It always ends with success, because a failing setup script can keep the session from starting.

**2. Network secret.** Type *Bearer*, host `api.tensorx.ai` or `api.nano-gpt.com`, value your key. The key never enters the VM, so no script there can read it. The host of a network secret needs no entry in the list of allowed domains.

**3. Environment variables.**

```text
SHIORI_PROVIDER=tensorx
SHIORI_AUTH=proxy
```

Use `nanogpt` if that is where your key is from.

## Your own machine

Once per machine. Shiori is then available in every project.

```sh
curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/v0.1.0/install.sh | sh
```

Then set `TENSORX_API_KEY` or `NANOGPT_API_KEY` in your shell's environment.

## In the repository

**Settings.** This goes into the project's `.claude/settings.json`. The permissions let Claude run Shiori without asking each time. The hook makes sure that Shiori is there.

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
  },
  "permissions": {
    "allow": [
      "Bash(shiori search *)",
      "Bash(shiori sync)",
      "Bash(shiori check)",
      "Bash(shiori chunk *)",
      "Bash(shiori eval)",
      "Bash(shiori doctor)",
      "Bash(shiori --agent-help *)"
    ]
  }
}
```

The permissions leave out `shiori sync --rebuild` and `--prune`, so Claude still asks before those. Remember that all of these commands [run the repository's chunkers](../README.md#start).

**The hook's script.** Copy [ensure-shiori.sh](../integrations/claude-code/ensure-shiori.sh) to `.claude/hooks/ensure-shiori.sh`. It does nothing when the expected version is there. If not:

- In a cloud session it installs Shiori.
- On someone's own machine it installs nothing. It prints one sentence with the install command, which Claude sees and can pass on.

**The hook is an addition, not a replacement** for the setup script: hooks and permissions of a repository don't apply in the cloud threads of Claude Code projects, nor do its hooks in sessions with several repositories ([Claude Code docs](https://code.claude.com/docs/en/cloud-environments)).

**A note for `CLAUDE.md` or `AGENTS.md`:**

```markdown
Search the content by meaning with `shiori search "…"`; see `shiori --agent-help`.
Run `shiori sync` before committing changed content.
```

**CI.** Hooks aren't cloned, so only the CI guarantees that vectors are up to date. It needs no key:

```yaml
- run: curl -fsSL https://raw.githubusercontent.com/symphonic-navigator/shiori/v0.1.0/install.sh | sh
- run: shiori check
```

## Check it

Start a new session and ask Claude to run `shiori doctor`. Every line should begin with `ok`; a `FAIL` names the next step.

## Update

Change the version in the setup script, in the hook and in the CI. A changed setup script reaches new sessions, not running ones.
