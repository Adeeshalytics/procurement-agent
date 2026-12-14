"""Secrets stay out of the repository."""

import subprocess

from procurement.config import REPO_ROOT


def test_env_example_has_only_empty_values():
    for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            assert value == "", f"{name} must be empty in .env.example"


def test_env_file_is_git_ignored():
    result = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=REPO_ROOT, check=False)
    assert result.returncode == 0
