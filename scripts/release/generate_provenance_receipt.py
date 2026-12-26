#!/usr/bin/env python3
"""Write a reproducible JSON provenance receipt for built server artifacts."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
import sys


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


def _core_revision(root: Path) -> str:
    cargo_toml = (root / "Cargo.toml").read_text(encoding="utf-8")
    match = re.search(r'dcc-mcp-core",\s*rev\s*=\s*"([0-9a-f]{40})"', cargo_toml)
    return match.group(1) if match else "unknown"


def _source_revision(root: Path) -> str:
    try:
        completed = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return completed.stdout.strip() or "unknown"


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
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repository": "dcc-mcp/dcc-mcp-server",
        "source_revision": _source_revision(root),
        "core_dependency_revision": _core_revision(root),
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
