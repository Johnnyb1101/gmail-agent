"""Install this clone's offline credential checks, independent of the active branch."""

import subprocess
from pathlib import Path


LAUNCHER = b"""#!/bin/sh
set -eu
dir=$(dirname "$0")
if command -v py >/dev/null 2>&1; then
    exec py -3 -I -B -S "$dir/gmail-agent-check.py" "@HOOK@"
fi
exec python3 -I -B -S "$dir/gmail-agent-check.py" "@HOOK@"
"""


def install():
    root = Path(__file__).resolve().parents[1]
    hooks_path = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=root, capture_output=True
    )
    if hooks_path.returncode != 1:
        raise SystemExit("Check core.hooksPath before installing. No files changed.")
    git_dir = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root
    )
    hooks = Path(git_dir.decode().strip()) / "hooks"
    hooks.mkdir(exist_ok=True)
    files = {"gmail-agent-check.py": Path(__file__).with_name("check_credentials.py").read_bytes()}
    for name in ("pre-commit", "pre-push"):
        files[name] = LAUNCHER.replace(b"@HOOK@", name.encode())

    for name, data in files.items():
        path = hooks / name
        if path.is_symlink() or (path.exists() and path.read_bytes() != data):
            raise SystemExit(f"Existing {name} differs. Review it first. No files changed.")
    for name, data in files.items():
        path = hooks / name
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(data)
        if name.startswith("pre-"):
            path.chmod(0o755)
    print("Credential checks installed in this clone's Git hooks directory.")


if __name__ == "__main__":
    install()
