#!/usr/bin/env python3
"""Install wHACKiest intelligent commit classification Git hooks."""
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOKS_DIR = ROOT / ".git" / "hooks"

PRE_COMMIT = """#!/usr/bin/env sh
python3 whackiest_tools/commit_classifier.py pre-commit
"""

PREPARE_MSG = """#!/usr/bin/env sh
python3 whackiest_tools/commit_classifier.py prepare-commit-msg "$1" "$2"
"""


def install() -> None:
    if not HOOKS_DIR.exists():
        raise SystemExit("Error: .git/hooks not found. Run from a Git repository.")

    for name, content in [("pre-commit", PRE_COMMIT), ("prepare-commit-msg", PREPARE_MSG)]:
        hook_path = HOOKS_DIR / name
        hook_path.write_text(content, encoding="utf-8")
        hook_path.chmod(hook_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print(f"Installed {hook_path}")

    print("\nReady! Stage any change and run `git commit` to test wHACKiest commit classification.")


if __name__ == "__main__":
    install()