#!/usr/bin/env python3
"""Pre-build the pinned dcc-mcp-gateway-admin frontend bundle inside Cargo's Core checkout.

``dcc-mcp-gateway-admin/build.rs`` reads ``crates/dcc-mcp-gateway-admin/src/generated/index.html``
when ``DCC_MCP_ADMIN_UI_PREBUILT=1`` is set, or invokes ``npm ci`` / ``vite build`` inside the
checkout's ``admin-ui/`` directory. Pre-building on the host lets isolated build environments
(such as manylinux2014 containers without Node/vx) reuse the generated HTML via a mounted
``CARGO_HOME``.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def _find_gateway_admin_manifest(root: Path) -> Path:
    completed = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    metadata = json.loads(completed.stdout)
    for package in metadata["packages"]:
        if package.get("name") == "dcc-mcp-gateway-admin":
            return Path(package["manifest_path"])
    raise FileNotFoundError("dcc-mcp-gateway-admin not found in cargo metadata graph")


def _tool_prefix(tool: str) -> list[str]:
    vx = shutil.which("vx")
    if vx:
        return [vx, tool]
    resolved = shutil.which(tool)
    if resolved:
        return [resolved]
    raise FileNotFoundError(f"neither 'vx' nor '{tool}' was found on PATH")


def _run_with_retries(command: list[str], cwd: Path, attempts: int = 3) -> None:
    for attempt in range(1, attempts + 1):
        result = subprocess.run(command, cwd=cwd, check=False)
        if result.returncode == 0:
            return
        if attempt == attempts:
            raise subprocess.CalledProcessError(result.returncode, command)
        print(
            f"::warning::command failed (attempt {attempt}/{attempts}): {' '.join(command)}; retrying in 15s...",
            file=sys.stderr,
        )
        time.sleep(15)


def _lightningcss_package() -> str:
    node = _tool_prefix("node")
    script = (
        "console.log(("
        "{'linux-x64':'lightningcss-linux-x64-gnu',"
        "'darwin-arm64':'lightningcss-darwin-arm64',"
        "'darwin-x64':'lightningcss-darwin-x64',"
        "'win32-x64':'lightningcss-win32-x64-msvc',"
        "'win32-arm64':'lightningcss-win32-arm64-msvc'}"
        ")[process.platform+'-'+process.arch]||'')"
    )
    completed = subprocess.run([*node, "-e", script], check=True, capture_output=True, text=True)
    return completed.stdout.strip()


def prebuild(root: Path) -> Path:
    """Build admin-ui in the pinned Core checkout and return generated index.html path."""
    manifest = _find_gateway_admin_manifest(root)
    core_root = manifest.parents[2]
    admin_ui = core_root / "admin-ui"
    output = manifest.parent / "src" / "generated" / "index.html"

    if not (admin_ui / "package.json").is_file():
        raise FileNotFoundError(f"admin-ui/package.json missing under {admin_ui}")

    npm = _tool_prefix("npm")
    node = _tool_prefix("node")
    tsc = admin_ui / "node_modules" / "typescript" / "bin" / "tsc"
    vite = admin_ui / "node_modules" / "vite" / "bin" / "vite.js"

    if not (tsc.is_file() and vite.is_file()):
        _run_with_retries([*npm, "ci", "--ignore-scripts", "--include=optional"], cwd=admin_ui)
        lightning_pkg = _lightningcss_package()
        if lightning_pkg:
            _run_with_retries([*npm, "install", lightning_pkg, "--no-save", "--ignore-scripts"], cwd=admin_ui)

    subprocess.run([*node, str(tsc), "-b"], cwd=admin_ui, check=True)
    subprocess.run([*node, str(vite), "build"], cwd=admin_ui, check=True)
    if not output.is_file():
        raise FileNotFoundError(f"admin UI build did not produce {output}")

    github_env = os.environ.get("GITHUB_ENV")
    if github_env:
        with Path(github_env).open("a", encoding="utf-8") as fh:
            fh.write("DCC_MCP_ADMIN_UI_PREBUILT=1\n")
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        output = prebuild(args.root.resolve())
    except (OSError, ValueError, json.JSONDecodeError, subprocess.CalledProcessError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
