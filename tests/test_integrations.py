"""The scripts for Claude Code, with `curl`, `uv` and `shiori` replaced by fakes."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from shiori import __version__

ROOT = Path(__file__).parent.parent
HOOK = ROOT / "integrations/claude-code/ensure-shiori.sh"
SETUP = ROOT / "integrations/claude-code/setup-script.sh"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine with its own PATH. `curl` serves install.sh, `uv` notes what it was asked to do."""

    class Machine:
        bin = tmp_path / "bin"
        log = tmp_path / "log"

        def tool(self, name, body):
            path = self.bin / name
            path.write_text(f"#!/bin/sh\n{body}\n")
            path.chmod(0o755)

        def run(self, *command, **env):
            base = {"PATH": str(self.bin), "HOME": str(tmp_path / "home"), "LOG": str(self.log)}
            return subprocess.run(command, env=base | env, capture_output=True, text=True, cwd=tmp_path)

        @property
        def asked(self):
            return self.log.read_text() if self.log.exists() else ""

    machine = Machine()
    machine.bin.mkdir()
    (tmp_path / "home").mkdir()
    for name in ("sh", "bash", "cat", "mkdir", "chmod", "rm", "mktemp"):
        (machine.bin / name).symlink_to(shutil.which(name))
    program = f"{machine.bin}/shiori"
    installed = f'printf \'#!/bin/sh\\necho "shiori {__version__}"\\n\' > "{program}"; chmod +x "{program}"'
    machine.tool("uv", f'echo "uv $*" >> "$LOG"; {installed}')
    machine.tool("curl", f'echo "curl $*" >> "$LOG"; cat "{ROOT}/install.sh"')
    return machine


def test_install_uses_uv_and_the_pinned_version(machine):
    done = machine.run("sh", str(ROOT / "install.sh"))
    assert done.returncode == 0, done.stderr
    assert f"git+https://github.com/symphonic-navigator/shiori@v{__version__}" in machine.asked
    assert "astral.sh" not in machine.asked


def test_install_gets_uv_first_when_it_is_missing(machine):
    uv = (machine.bin / "uv").read_text()
    (machine.bin / "uv").unlink()
    (machine.bin / "uv.real").write_text(uv)
    machine.tool(
        "curl",
        f'echo "curl $*" >> "$LOG"; echo \'mkdir -p "$HOME/.local/bin"; cat "{machine.bin}/uv.real" '
        '> "$HOME/.local/bin/uv"; chmod +x "$HOME/.local/bin/uv"\'',
    )
    done = machine.run("sh", str(ROOT / "install.sh"))
    assert done.returncode == 0, done.stderr
    assert "https://astral.sh/uv/install.sh" in machine.asked and "uv tool install" in machine.asked


@pytest.mark.parametrize("broken", ["uv", "curl"])
def test_install_reports_errors(machine, broken):
    if broken == "curl":
        (machine.bin / "uv").unlink()
    machine.tool(broken, "exit 7")
    done = machine.run("sh", str(ROOT / "install.sh"))
    assert done.returncode != 0 and "Shiori" in done.stderr


def test_the_hook_installs_in_a_cloud_session(machine):
    done = machine.run("sh", str(HOOK), CLAUDE_CODE_REMOTE="true")
    assert done.returncode == 0 and "uv tool install" in machine.asked
    assert f"/v{__version__}/install.sh" in machine.asked
    assert len(done.stdout.splitlines()) == 1 and __version__ in done.stdout


def test_the_hook_only_prints_a_line_on_someones_own_machine(machine):
    done = machine.run("sh", str(HOOK))
    assert done.returncode == 0 and machine.asked == ""
    assert len(done.stdout.splitlines()) == 1 and "install.sh | sh" in done.stdout


@pytest.mark.parametrize("env", [{}, {"CLAUDE_CODE_REMOTE": "true"}])
def test_the_hook_does_nothing_when_shiori_is_there(machine, env):
    machine.tool("shiori", f'echo "shiori {__version__}"')
    done = machine.run("sh", str(HOOK), **env)
    assert (done.returncode, done.stdout, done.stderr, machine.asked) == (0, "", "", "")


def test_the_hook_replaces_another_version_in_the_cloud(machine):
    machine.tool("shiori", 'echo "shiori 0.0.1"')
    machine.run("sh", str(HOOK), CLAUDE_CODE_REMOTE="true")
    assert "uv tool install" in machine.asked


@pytest.mark.parametrize("broken", ["curl", "uv"])
def test_the_hook_always_ends_with_success(machine, broken):
    machine.tool(broken, "echo oops; echo oops >&2; exit 22")
    done = machine.run("sh", str(HOOK), CLAUDE_CODE_REMOTE="true")
    assert done.returncode == 0 and len(done.stdout.splitlines()) == 1 and "could not" in done.stdout


def test_the_setup_script_installs(machine):
    done = machine.run("bash", str(SETUP))
    assert done.returncode == 0 and "uv tool install" in machine.asked and "could not" not in done.stdout


@pytest.mark.parametrize("broken", ["curl", "uv"])
def test_the_setup_script_always_ends_with_success(machine, broken):
    machine.tool(broken, "exit 22")
    done = machine.run("bash", str(SETUP))
    assert done.returncode == 0 and "could not be installed" in done.stdout


def test_the_hook_settings():
    settings = json.loads((ROOT / "integrations/claude-code/settings.json").read_text())
    (hook,) = settings["hooks"]["SessionStart"]
    assert hook["matcher"] == "startup|resume" and "ensure-shiori.sh" in hook["hooks"][0]["command"]
    assert "Bash(shiori search *)" in settings["permissions"]["allow"]
    assert os.access(HOOK, os.R_OK)
