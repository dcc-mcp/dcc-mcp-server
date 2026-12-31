"""Unit tests for the provenance receipt generator."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from scripts.release.generate_provenance_receipt import _core_revision

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release" / "generate_provenance_receipt.py"


def test_generate_provenance_receipt_records_core_rev_and_digests(tmp_path: Path) -> None:
    asset = tmp_path / "dcc-mcp-server.exe"
    payload = b"preview-binary"
    asset.write_bytes(payload)
    out = tmp_path / "provenance-receipt-windows-x86_64.json"

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--version",
            "0.22.7",
            "--platform",
            "windows-x86_64",
            "--publish-mode",
            "non_publishing_preview",
            "--asset",
            str(asset),
            "--output",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    receipt = json.loads(out.read_text(encoding="utf-8"))
    assert receipt["schema"] == "dcc-mcp-server.provenance.v1"
    assert receipt["repository"] == "dcc-mcp/dcc-mcp-server"
    root = SCRIPT.parents[2]
    manifest = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))
    assert receipt["core_dependency_revision"] == manifest["workspace"]["dependencies"]["dcc-mcp-sidecar"]["rev"]
    assert receipt["cargo_lock_sha256"] == hashlib.sha256((root / "Cargo.lock").read_bytes()).hexdigest()
    assert len(receipt["source_revision"]) == 40
    assert receipt["publish_mode"] == "non_publishing_preview"
    assert receipt["artifacts"] == [
        {
            "name": "dcc-mcp-server.exe",
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    ]


@pytest.mark.parametrize(
    ("revision", "locked", "error"),
    [
        ("main", "a" * 40, "full Core commit"),
        ("b" * 40, "a" * 40, "exactly one Core revision"),
        ("a" * 40, "b" * 40, "different Core source"),
        ("a" * 40, None, "missing Core crates"),
    ],
)
def test_inconsistent_core_pins_cannot_produce_receipts(tmp_path, revision, locked, error):
    url = "https://github.com/dcc-mcp/dcc-mcp-core"
    pin = "a" * 40
    (tmp_path / "Cargo.toml").write_text(
        "[workspace.dependencies]\n"
        f'dcc-mcp-http = {{ git = "{url}", rev = "{pin}" }}\n'
        f'dcc-mcp-sidecar = {{ git = "{url}", rev = "{revision}" }}\n',
        encoding="utf-8",
    )
    lock = f'[[package]]\nname = "dcc-mcp-http"\nsource = "git+{url}?rev={pin}#{pin}"\n'
    if locked:
        lock += f'[[package]]\nname = "dcc-mcp-sidecar"\nsource = "git+{url}?rev={pin}#{locked}"\n'
    (tmp_path / "Cargo.lock").write_text(lock, encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        _core_revision(tmp_path)
