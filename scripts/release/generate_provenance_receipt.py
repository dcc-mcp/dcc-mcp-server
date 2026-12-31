#!/usr/bin/env python3
"""Write a reproducible JSON provenance receipt for built server artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _command_version(cmd: list[str]) -> str:
    try:
        completed = subprocess.run(cmd, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return completed.stdout.strip().splitlines()[0] if completed.stdout.strip() else "unknown"


CORE_URL = "https://github.com/dcc-mcp/dcc-mcp-core"


def _core_revision(root: Path) -> str:
    """Report a pin only if every declared and resolved Core crate agrees."""
    workspace = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))["workspace"]
    names = set()
    revisions = set()
    for name, dependency in workspace["dependencies"].items():
        if not name.startswith("dcc-mcp-"):
            continue
        if not isinstance(dependency, dict) or dependency.get("git") != CORE_URL:
            raise ValueError(f"{name} must use the official Core repository")
        rev = dependency.get("rev", "")
        if not re.fullmatch(r"[0-9a-f]{40}", rev):
            raise ValueError(f"{name} requires a full Core commit SHA")
        names.add(name)
        revisions.add(rev)
    if len(revisions) != 1:
        raise ValueError("expected exactly one Core revision")
    revision = revisions.pop()
    expected = f"git+{CORE_URL}?rev={revision}#{revision}"
    lock = tomllib.loads((root / "Cargo.lock").read_text(encoding="utf-8"))
    for package in lock["package"]:
        name = package["name"]
        if name == "dcc-mcp-server" or not name.startswith("dcc-mcp-"):
            continue
        if package.get("source") != expected:
            raise ValueError(f"{name} has a different Core source in Cargo.lock")
        names.discard(name)
    if names:
        raise ValueError(f"missing Core crates in Cargo.lock: {sorted(names)}")
    return revision


def _source_revision(root: Path) -> str:
    try:
        completed = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("cannot determine the Server source commit") from None
    revision = completed.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("expected a full Server commit SHA")
    return revision


def build_receipt(
    *,
    root: Path,
    version: str,
    platform_label: str,
    features: str,
    assets: list[Path],
    publish_mode: str,
) -> dict:
    artifact_entries = []
    for asset in assets:
        if not asset.is_file():
            raise FileNotFoundError(f"artifact not found: {asset}")
        artifact_entries.append(
            {
                "name": asset.name,
                "size_bytes": asset.stat().st_size,
                "sha256": _sha256(asset),
            }
        )
    return {
        "schema": "dcc-mcp-server.provenance.v1",
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repository": "dcc-mcp/dcc-mcp-server",
        "source_revision": _source_revision(root),
        "core_dependency_revision": _core_revision(root),
        "cargo_lock_sha256": _sha256(root / "Cargo.lock"),
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "version": version,
        "platform": platform_label,
        "publish_mode": publish_mode,
        "features": [f.strip() for f in features.split(",") if f.strip()],
        "toolchain": {
            "os": f"{platform.system()} {platform.release()}",
            "arch": platform.machine(),
            "rustc": _command_version(["rustc", "--version"]),
            "cargo": _command_version(["cargo", "--version"]),
            "python": platform.python_version(),
        },
        "artifacts": artifact_entries,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--features", default="server,gateway-auto,gateway-daemon,admin,sentry")
    parser.add_argument("--publish-mode", default="non_publishing_preview")
    parser.add_argument("--asset", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        receipt = build_receipt(
            root=Path.cwd().resolve(),
            version=args.version,
            platform_label=args.platform,
            features=args.features,
            assets=args.asset,
            publish_mode=args.publish_mode,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes((json.dumps(receipt, indent=2) + "\n").encode("utf-8"))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
