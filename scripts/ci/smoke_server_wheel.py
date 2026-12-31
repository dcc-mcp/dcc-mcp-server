"""Test installation, upgrade and rollback of a native Server wheel in an isolated venv."""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

PRIOR_SERVER = "0.22.6"
CORE_VERSIONS = ("0.22.6", "0.22.7")


def probe(core_version: str, server_version: str, digest: str) -> None:
    """Run under the venv interpreter, never from the source tree."""
    import dcc_mcp_server
    from dcc_mcp_core import _core
    from dcc_mcp_core._server._gateway_server_bin import _resolve_server_bin

    binary = dcc_mcp_server.binary_path().resolve()
    if Path(sys.prefix).resolve() not in binary.parents or Path(_resolve_server_bin()).resolve() != binary:
        raise RuntimeError("Core and the installed Server must resolve the same venv executable")
    if _core.__version__ != core_version or dcc_mcp_server.__version__ != server_version:
        raise RuntimeError("installed Core or Server version differs from the requested wheel")
    if digest and hashlib.sha256(binary.read_bytes()).hexdigest() != digest:
        raise RuntimeError("installed binary differs from the verified release binary")
    command = [str(binary)]
    output = subprocess.check_output(command + ["--version"], text=True, timeout=30)
    if server_version not in output.split():
        raise RuntimeError(f"unexpected server version response: {output!r}")
    for args in (["--help"], ["gateway", "--help"], ["sidecar", "--help"]):
        subprocess.run(command + args, check=True, stdout=subprocess.DEVNULL, timeout=30)
    if sys.platform == "darwin":
        subprocess.run(["arch", "-x86_64", str(binary), "--version"], check=True, timeout=30)
    print(f"Core {core_version} resolved Server {server_version}, SHA-256 {digest or 'baseline'}")


def smoke(wheel: Path, binary: Path, version: str, wheelhouse: Path | None) -> None:
    """Use pip's normal dependency resolver for both the upgrade and the rollback."""
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        venv.create(root, with_pip=True)
        python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("DCC_MCP_")}
        env["PATH"] = str(python.parent) + os.pathsep + env["PATH"]
        env["DCC_MCP_DISABLE_DEFAULT_SKILL_PATHS"] = "1"
        pip = [
            str(python),
            "-I",
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--only-binary=:all:",
        ]
        if wheelhouse:
            pip += ["--no-index", "--find-links", str(wheelhouse.resolve())]
        baseline = f"dcc-mcp-server=={PRIOR_SERVER}"
        for core, server, expected, sha in (
            (CORE_VERSIONS[0], baseline, PRIOR_SERVER, ""),
            (CORE_VERSIONS[0], str(wheel.resolve()), version, digest),
            (CORE_VERSIONS[1], str(wheel.resolve()), version, digest),
            (CORE_VERSIONS[1], baseline, PRIOR_SERVER, ""),
        ):
            subprocess.run(pip + [f"dcc-mcp-core=={core}", server], cwd=temp, env=env, check=True, timeout=180)
            subprocess.run(
                [str(python), "-I", str(Path(__file__).resolve()), "--probe", core, expected, sha],
                cwd=temp,
                env=env,
                check=True,
                timeout=150,
            )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        probe(*sys.argv[2:])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("wheel", type=Path)
        parser.add_argument("--binary", type=Path, required=True)
        parser.add_argument("--version", required=True)
        parser.add_argument("--wheelhouse", type=Path, help="Use only local baseline wheels")
        args = parser.parse_args()
        smoke(args.wheel, args.binary, args.version, args.wheelhouse)
