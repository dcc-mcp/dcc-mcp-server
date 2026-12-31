"""Unit tests for server wheel extraction and verification."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from scripts.release import server_wheel_verify as verify

_SAMPLE_OTOOL_BUILD_VERSION = """
dcc-mcp-server-macos-universal2 (architecture arm64):
Load command 9
      cmd LC_BUILD_VERSION
  cmdsize 32
 platform 1
    minos 11.0
      sdk 15.2
   ntools 1
"""

_SAMPLE_OTOOL_MIN_MACOSX = """
dcc-mcp-server-macos-universal2 (architecture x86_64):
Load command 9
      cmd LC_VERSION_MIN_MACOSX
  cmdsize 16
  version 10.12
      sdk 15.2
"""

_SAMPLE_OTOOL_LIBS = """
dcc-mcp-server-macos-universal2 (architecture x86_64):
\t/System/Library/Frameworks/Security.framework/Versions/A/Security (compatibility version 1.0.0, current version 61439.62.2)
\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1351.0.0)
"""


def _write_wheel(wheel_dir: Path, name: str, members: dict[str, bytes]) -> Path:
    wheel_dir.mkdir(parents=True, exist_ok=True)
    path = wheel_dir / name
    with ZipFile(path, "w") as zf:
        for member, payload in members.items():
            zf.writestr(member, payload)
    return path


def _fake_runner(lipo_output: str = "x86_64 arm64\n", libs_output: str = _SAMPLE_OTOOL_LIBS):
    def run(cmd, check, capture_output, text):
        if cmd[0] == "lipo":
            return SimpleNamespace(stdout=lipo_output)
        if cmd[0] == "otool" and "-l" in cmd:
            arch = cmd[cmd.index("-arch") + 1]
            stdout = _SAMPLE_OTOOL_MIN_MACOSX if arch == "x86_64" else _SAMPLE_OTOOL_BUILD_VERSION
            return SimpleNamespace(stdout=stdout)
        if cmd[0] == "otool" and "-L" in cmd:
            return SimpleNamespace(stdout=libs_output)
        raise AssertionError(f"Unexpected command: {cmd}")

    return run


def test_parse_wheel_macos_targets_universal2() -> None:
    targets = verify.parse_wheel_macos_targets(
        "dcc_mcp_server-0.22.7-py3-none-macosx_10_12_x86_64.macosx_11_0_arm64.macosx_11_0_universal2.whl"
    )
    assert targets == {
        "x86_64": (10, 12, 0),
        "arm64": (11, 0, 0),
        "universal2": (11, 0, 0),
    }


def test_parse_deployment_target_handles_both_load_commands() -> None:
    assert verify.parse_deployment_target(_SAMPLE_OTOOL_BUILD_VERSION, "arm64") == (11, 0, 0)
    assert verify.parse_deployment_target(_SAMPLE_OTOOL_MIN_MACOSX, "x86_64") == (10, 12, 0)


def test_parse_deployment_target_rejects_missing_load_command() -> None:
    with pytest.raises(ValueError, match="No macOS deployment target"):
        verify.parse_deployment_target("Load command 0\n  cmd LC_SEGMENT_64\n", "x86_64")


def test_parse_linked_dylibs_skips_header() -> None:
    assert verify.parse_linked_dylibs(_SAMPLE_OTOOL_LIBS, "x86_64") == [
        "/System/Library/Frameworks/Security.framework/Versions/A/Security",
        "/usr/lib/libSystem.B.dylib",
    ]


def test_verify_macho_universal2_rejects_missing_slice(monkeypatch, tmp_path: Path) -> None:
    binary = tmp_path / "dcc-mcp-server"
    binary.write_bytes(b"bin")
    monkeypatch.setattr(verify.subprocess, "run", _fake_runner(lipo_output="x86_64\n"))

    with pytest.raises(ValueError, match="Expected universal2 slices"):
        verify.verify_macho_universal2(binary)


def test_verify_macho_universal2_rejects_non_system_dylib(monkeypatch, tmp_path: Path) -> None:
    binary = tmp_path / "dcc-mcp-server"
    binary.write_bytes(b"bin")
    bad_libs = (
        _SAMPLE_OTOOL_LIBS + "\t/opt/homebrew/lib/libfoo.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
    )
    monkeypatch.setattr(verify.subprocess, "run", _fake_runner(libs_output=bad_libs))

    with pytest.raises(ValueError, match="non-system dylib"):
        verify.verify_macho_universal2(binary)


def test_verify_macho_universal2_rejects_deployment_target_above_wheel_tag(monkeypatch, tmp_path: Path) -> None:
    binary = tmp_path / "dcc-mcp-server"
    binary.write_bytes(b"bin")
    monkeypatch.setattr(verify.subprocess, "run", _fake_runner())

    with pytest.raises(ValueError, match="exceeds wheel tag"):
        verify.verify_macho_universal2(binary, {"x86_64": (10, 11, 0), "arm64": (11, 0, 0)})


def test_extract_and_verify_single_member_and_bundle_parity(monkeypatch, tmp_path: Path) -> None:
    payload = b"universal2-binary-payload"
    wheel_dir = tmp_path / "wheels"
    _write_wheel(
        wheel_dir,
        "dcc_mcp_server-0.22.7-py3-none-macosx_10_12_x86_64.macosx_11_0_arm64.macosx_11_0_universal2.whl",
        {
            "dcc_mcp_server-0.22.7.data/scripts/dcc-mcp-server": payload,
            "dcc_mcp_server/__init__.py": b"",
        },
    )
    out = tmp_path / "dcc-mcp-server-macos-universal2"
    monkeypatch.setattr(verify.subprocess, "run", _fake_runner())

    extracted_sha = verify.extract_and_verify(wheel_dir, out)
    assert extracted_sha == hashlib.sha256(payload).hexdigest()
    assert out.read_bytes() == payload
    if os.name != "nt":
        assert os.stat(out).st_mode & stat.S_IXUSR

    bundle = tmp_path / "dcc-mcp-server-0.22.7-macos-universal2.zip"
    with ZipFile(bundle, "w") as zf:
        zf.writestr("dcc-mcp-server", payload)
        zf.writestr("LICENSE", b"MIT")

    assert verify.verify_bundle_parity(wheel_dir, out, bundle) == extracted_sha


def test_extract_rejects_duplicate_script_members(tmp_path: Path) -> None:
    wheel_dir = tmp_path / "wheels"
    _write_wheel(
        wheel_dir,
        "dcc_mcp_server-0.22.7-py3-none-macosx_11_0_universal2.whl",
        {
            "a.data/scripts/dcc-mcp-server": b"one",
            "b.data/scripts/dcc-mcp-server": b"two",
        },
    )

    with pytest.raises(ValueError, match="Expected exactly 1"):
        verify.extract_and_verify(wheel_dir, tmp_path / "out")


def test_extract_rejects_multiple_wheels(tmp_path: Path) -> None:
    wheel_dir = tmp_path / "wheels"
    _write_wheel(wheel_dir, "dcc_mcp_server-0.22.7-py3-none-macosx_11_0_universal2.whl", {})
    _write_wheel(wheel_dir, "dcc_mcp_server-0.22.8-py3-none-macosx_11_0_universal2.whl", {})

    with pytest.raises(ValueError, match="Expected exactly 1 dcc_mcp_server wheel"):
        verify.extract_and_verify(wheel_dir, tmp_path / "out")


def test_verify_bundle_parity_rejects_mismatch(tmp_path: Path) -> None:
    wheel_dir = tmp_path / "wheels"
    _write_wheel(
        wheel_dir,
        "dcc_mcp_server-0.22.7-py3-none-macosx_11_0_universal2.whl",
        {"dcc_mcp_server-0.22.7.data/scripts/dcc-mcp-server": b"expected"},
    )
    raw = tmp_path / "dcc-mcp-server-macos-universal2"
    raw.write_bytes(b"expected")
    bundle = tmp_path / "bundle.zip"
    with ZipFile(bundle, "w") as zf:
        zf.writestr("dcc-mcp-server", b"tampered")

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify.verify_bundle_parity(wheel_dir, raw, bundle)


@pytest.mark.parametrize(
    ("platform", "binary"),
    [("manylinux2014_x86_64.manylinux_2_17_x86_64", "dcc-mcp-server"), ("win_amd64", "dcc-mcp-server.exe")],
)
def test_native_archives_use_wheel_binary(tmp_path: Path, platform: str, binary: str) -> None:
    wheel_dir = tmp_path / "wheels"
    payload = b"binary from the platform wheel"
    _write_wheel(
        wheel_dir,
        f"dcc_mcp_server-0.22.7-py3-none-{platform}.whl",
        {f"dcc_mcp_server-0.22.7.data/scripts/{binary}": payload},
    )
    raw = tmp_path / binary
    sha = verify.extract_and_verify(wheel_dir, raw)
    assert sha == hashlib.sha256(payload).hexdigest()
    bundle = tmp_path / "bundle.zip"
    with ZipFile(bundle, "w") as archive:
        archive.writestr(binary, payload)
    assert verify.verify_bundle_parity(wheel_dir, raw, bundle) == sha
    raw.write_bytes(b"an unrelated build")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify.verify_bundle_parity(wheel_dir, raw, bundle)
