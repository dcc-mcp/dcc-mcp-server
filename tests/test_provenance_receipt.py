"""Unit tests for the provenance receipt generator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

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
    assert receipt["core_dependency_revision"] == "a84ea09a6ed7f01ba38499345ad9a7cf1ba829f0"
    assert receipt["publish_mode"] == "non_publishing_preview"
    assert receipt["artifacts"] == [
        {
            "name": "dcc-mcp-server.exe",
            "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    ]
