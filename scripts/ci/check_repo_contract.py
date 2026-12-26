#!/usr/bin/env python3
"""Enforce the five repository layout contract rules."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys

ROOT_ALLOWLIST = re.compile(
    r"^(?:"
    r"(?:AGENTS|CLAUDE|GEMINI)\.md|"
    r"\.(?:cursorrules|windsurfrules|clinerules)|"
    r"vx\.(?:toml|lock)|"
    r"justfile|"
    r"rust-toolchain\.toml|"
    r"Cargo\.(?:toml|lock)|"
    r"package(?:-lock)?\.json|"
    r"pyproject\.toml|"
    r"\.pre-commit-config\.yaml|"
    r"\.typos\.toml|"
    r"clippy\.toml|"
    r"\.editorconfig|"
    r"renovate\.json|"
    r"codecov\.yml|"
    r"release-please-config\.json|"
    r"\.release-please-manifest\.json|"
    r"CHANGELOG\.md|"
    r"README.*\.md|"
    r"CONTRIBUTING\.md|"
    r"SECURITY\.md|"
    r"CODE_OF_CONDUCT\.md|"
    r"LICENSE|"
    r"NOTICE|"
    r"THIRD_PARTY_NOTICES\.txt|"
    r"install.*\.(?:sh|ps1)|"
    r"Dockerfile|"
    r"action\.yml|"
    r"distribution\.toml|"
    r"Cross\.toml|"
    r"\.gitattributes|"
    r"\.gitignore|"
    r"\.gitmessage|"
    r"\.gitmodules"
    r")$",
    re.IGNORECASE,
)

FORBIDDEN_ARTIFACTS = re.compile(
    r"(?:^|/)(?:[^/]*\.(?:log|tmp|out|o|pyc)|coverage\.json|audit-result\.json)$|^(?:target|dist|build)/",
    re.IGNORECASE,
)


def _tracked_files(root: Path) -> list[str]:
    completed = subprocess.run(["git", "ls-files"], cwd=root, check=True, capture_output=True, text=True)
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def check(root: Path) -> list[str]:
    errors: list[str] = []
    files = _tracked_files(root)

    for rel in files:
        if "/" not in rel and not ROOT_ALLOWLIST.match(rel):
            errors.append(f"root file outside allowlist: {rel}")
        if FORBIDDEN_ARTIFACTS.search(rel):
            errors.append(f"tracked build artifact: {rel}")

    justfiles = [rel for rel in files if re.match(r"^\.?justfile$", rel, re.IGNORECASE)]
    if justfiles != ["justfile"]:
        errors.append(f"expected lowercase 'justfile' only, found: {justfiles}")

    vx_toml = root / "vx.toml"
    if vx_toml.is_file():
        text = vx_toml.read_text(encoding="utf-8")
        if (root / "justfile").is_file() and re.search(r"^\[scripts\]", text, re.MULTILINE):
            errors.append("vx.toml must not define [scripts] when justfile exists")
        if (root / "rust-toolchain.toml").is_file() and re.search(r"^rust\s*=", text, re.MULTILINE):
            errors.append("vx.toml must not pin rust when rust-toolchain.toml exists")

    for agent_doc in ("CLAUDE.md", "GEMINI.md", ".cursorrules", ".windsurfrules", ".clinerules"):
        path = root / agent_doc
        if path.is_file() and "AGENTS.md" not in path.read_text(encoding="utf-8"):
            errors.append(f"{agent_doc} must point to AGENTS.md")

    return errors


def main() -> int:
    errors = check(Path.cwd().resolve())
    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1
    print("repo contract OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
