"""Put a new version into every file that names one: `uv run tools/set_version.py 0.2.0`."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
FILES = [
    "pyproject.toml",
    "src/shiori/__init__.py",
    "README.md",
    "install.sh",
    "docs/claude-code.md",
    "integrations/claude-code/setup-script.sh",
    "integrations/claude-code/ensure-shiori.sh",
]

new = sys.argv[1] if len(sys.argv) == 2 else ""
if not re.fullmatch(r"\d+\.\d+\.\d+", new):
    sys.exit("usage: uv run tools/set_version.py X.Y.Z")
old = re.search(r'^version = "(.+)"$', (ROOT / "pyproject.toml").read_text(), re.M)[1]
for name in FILES:
    path = ROOT / name
    path.write_text(re.sub(rf"(?<![\d.]){re.escape(old)}(?![\d.])", new, path.read_text()))
    print(f"{name}: {old} -> {new}")
subprocess.run(["uv", "lock"], cwd=ROOT, check=True)
