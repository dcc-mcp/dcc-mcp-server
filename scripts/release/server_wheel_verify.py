#!/usr/bin/env python3
"""Extract and verify the platform binary from a dcc-mcp-server wheel."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

REQUIRED_ARCHES = ("x86_64", "arm64")
ALLOWED_DYLIB_PREFIXES = ("/System/Library/", "/usr/lib/")
_PLATFORM_TAG_RE = re.compile(r"^macosx_(\d+)_(\d+)_(x86_64|arm64|universal2)$")
_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_CHUNK_SIZE = 1024 * 1024


def _github_error(message: str) -> None:
    print(f"::error::{message}", file=sys.stderr)


def _find_single_wheel(wheel_dir: Path) -> Path:
    wheels = sorted(wheel_dir.glob("dcc_mcp_server-*.whl"))
    if len(wheels) != 1:
        raise ValueError(f"Expected exactly 1 dcc_mcp_server wheel in {wheel_dir}, found {len(wheels)}: {wheels}")
    return wheels[0]


def _find_single_wheel_script_member(zf: ZipFile, binary_name: str = "dcc-mcp-server") -> str:
    matches = []
    for info in zf.infolist():
        if info.is_dir():
            continue
        parts = info.filename.split("/")
        if len(parts) == 3 and parts[0].endswith(".data") and parts[1] == "scripts" and parts[2] == binary_name:
            matches.append(info.filename)
    if len(matches) != 1:
        raise ValueError(
            f"Expected exactly 1 .data/scripts/{binary_name} member in wheel, found {len(matches)}: {matches}"
        )
    return matches[0]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_zip_member(zf: ZipFile, member: str) -> str:
    digest = hashlib.sha256()
    with zf.open(member, "r") as handle:
        while True:
            chunk = handle.read(_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _parse_version_tuple(raw: str) -> tuple[int, int, int]:
    match = _VERSION_RE.search(raw)
    if not match:
        raise ValueError(f"Could not parse macOS version from {raw!r}")
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3)) if match.group(3) else 0
    return (major, minor, patch)


def parse_wheel_macos_targets(wheel_name: str) -> dict[str, tuple[int, int, int]]:
    """Parse declared macOS deployment targets from a wheel filename."""
    if not wheel_name.endswith(".whl"):
        raise ValueError(f"Not a wheel filename: {wheel_name!r}")
    stem = wheel_name[:-4]
    parts = stem.split("-")
    if len(parts) < 5:
        raise ValueError(f"Unexpected wheel filename structure: {wheel_name!r}")
    platform_field = parts[-1]
    targets: dict[str, tuple[int, int, int]] = {}
    for tag in platform_field.split("."):
        match = _PLATFORM_TAG_RE.match(tag)
        if not match:
            continue
        major = int(match.group(1))
        minor = int(match.group(2))
        arch = match.group(3)
        targets[arch] = (major, minor, 0)
    return targets


def parse_deployment_target(otool_l_output: str, arch: str) -> tuple[int, int, int]:
    """Extract the macOS deployment target from `otool -arch <arch> -l` output."""
    found: list[tuple[int, int, int]] = []
    current_cmd: str | None = None
    current_platform: str | None = None

    for raw_line in otool_l_output.splitlines():
        line = raw_line.strip()
        if line.startswith("Load command "):
            current_cmd = None
            current_platform = None
            continue
        if line.startswith("cmd "):
            current_cmd = line.split(None, 1)[1].strip()
            continue
        if current_cmd == "LC_BUILD_VERSION":
            if line.startswith("platform "):
                current_platform = line.split(None, 1)[1].strip()
            elif line.startswith("minos ") and current_platform in (None, "1"):
                found.append(_parse_version_tuple(line.split(None, 1)[1]))
        elif current_cmd == "LC_VERSION_MIN_MACOSX" and line.startswith("version "):
            found.append(_parse_version_tuple(line.split(None, 1)[1]))

    unique = sorted(set(found))
    if not unique:
        raise ValueError(f"No macOS deployment target load command found for {arch} slice")
    if len(unique) > 1:
        raise ValueError(f"Conflicting macOS deployment targets for {arch} slice: {unique}")
    return unique[0]


def parse_linked_dylibs(otool_libs_output: str, arch: str) -> list[str]:
    """Extract linked dylib install names from `otool -arch <arch> -L` output."""
    lines = [line for line in otool_libs_output.splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"Empty `otool -L` output for {arch} slice")

    dylibs: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not line[0].isspace() and stripped.endswith(":"):
            continue
        if " (compatibility version " in stripped:
            path = stripped.split(" (compatibility version ", 1)[0]
        else:
            path = stripped.split(" (", 1)[0]
        dylibs.append(path)

    if not dylibs:
        raise ValueError(f"No linked dylibs reported for {arch} slice")
    return dylibs


def _run_cmd(cmd: list[str]) -> str:
    completed = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return completed.stdout


def _format_version(version: tuple[int, int, int]) -> str:
    if version[2]:
        return f"{version[0]}.{version[1]}.{version[2]}"
    return f"{version[0]}.{version[1]}"


def verify_macho_universal2(
    binary: Path,
    wheel_targets: dict[str, tuple[int, int, int]] | None = None,
) -> dict[str, object]:
    """Verify architectures, deployment targets, and linked dylibs for both slices."""
    archs_output = _run_cmd(["lipo", "-archs", str(binary)]).strip()
    archs = tuple(archs_output.split())
    if set(archs) != set(REQUIRED_ARCHES) or len(archs) != len(REQUIRED_ARCHES):
        raise ValueError(f"Expected universal2 slices {REQUIRED_ARCHES}, got {archs!r} from `lipo -archs`")

    targets = wheel_targets or {}
    slices: dict[str, dict[str, object]] = {}

    for arch in REQUIRED_ARCHES:
        load_cmds = _run_cmd(["otool", "-arch", arch, "-l", str(binary)])
        minos = parse_deployment_target(load_cmds, arch)
        declared = targets.get(arch) or targets.get("universal2")
        if declared is not None and minos > declared:
            raise ValueError(
                f"{arch} slice deployment target {_format_version(minos)} exceeds wheel tag {_format_version(declared)}"
            )

        libs_output = _run_cmd(["otool", "-arch", arch, "-L", str(binary)])
        dylibs = parse_linked_dylibs(libs_output, arch)
        non_system = [lib for lib in dylibs if not lib.startswith(ALLOWED_DYLIB_PREFIXES)]
        if non_system:
            raise ValueError(f"{arch} slice links non-system dylib(s): {non_system}")

        slices[arch] = {
            "deployment_target": _format_version(minos),
            "declared_tag_target": _format_version(declared) if declared is not None else None,
            "dylibs": dylibs,
        }

    return {"archs": list(archs), "slices": slices}


def _binary_name(wheel: Path) -> str:
    return "dcc-mcp-server.exe" if wheel.name.endswith("-win_amd64.whl") else "dcc-mcp-server"


def extract_and_verify(wheel_dir: Path, output: Path) -> str:
    """Extract the single platform binary from the built wheel and verify it."""
    wheel_path = _find_single_wheel(wheel_dir)
    wheel_targets = parse_wheel_macos_targets(wheel_path.name) if "-macosx_" in wheel_path.name else None

    output.parent.mkdir(parents=True, exist_ok=True)
    member_digest = hashlib.sha256()
    with ZipFile(wheel_path, "r") as zf:
        member = _find_single_wheel_script_member(zf, _binary_name(wheel_path))
        with zf.open(member, "r") as src, output.open("wb") as dst:
            while True:
                chunk = src.read(_CHUNK_SIZE)
                if not chunk:
                    break
                member_digest.update(chunk)
                dst.write(chunk)

    mode = os.stat(output).st_mode
    os.chmod(output, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH | stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

    expected_sha = member_digest.hexdigest()
    extracted_sha = _sha256_file(output)
    if extracted_sha != expected_sha:
        raise ValueError(f"Extracted binary SHA-256 {extracted_sha} != wheel member SHA-256 {expected_sha}")

    print(f"wheel: {wheel_path.name}")
    print(f"member: {member}")
    print(f"sha256: {extracted_sha}")
    if wheel_targets is None:
        return extracted_sha
    report = verify_macho_universal2(output, wheel_targets)
    print(f"lipo archs: {' '.join(report['archs'])}")
    slices = report["slices"]
    for arch in REQUIRED_ARCHES:
        info = slices[arch]
        declared = info["declared_tag_target"] or "n/a"
        print(f"slice {arch}: deployment_target={info['deployment_target']} (wheel_tag={declared})")
        for lib in info["dylibs"]:
            print(f"  dylib: {lib}")
    return extracted_sha


def verify_bundle_parity(wheel_dir: Path, raw_bin: Path, bundle: Path) -> str:
    """Verify identical SHA-256 across wheel member, extracted raw binary, and zip bundle binary."""
    wheel_path = _find_single_wheel(wheel_dir)
    if not raw_bin.is_file():
        raise FileNotFoundError(f"Extracted binary not found: {raw_bin}")
    if not bundle.is_file():
        raise FileNotFoundError(f"Portable bundle not found: {bundle}")

    binary = _binary_name(wheel_path)
    with ZipFile(wheel_path, "r") as wf:
        wheel_member = _find_single_wheel_script_member(wf, binary)
        wheel_sha = _sha256_zip_member(wf, wheel_member)

    raw_sha = _sha256_file(raw_bin)

    with ZipFile(bundle, "r") as bf:
        bundle_matches = [info.filename for info in bf.infolist() if not info.is_dir() and info.filename == binary]
        if len(bundle_matches) != 1:
            raise ValueError(f"Expected exactly 1 {binary} member in {bundle}, found {bundle_matches}")
        bundle_sha = _sha256_zip_member(bf, bundle_matches[0])

    if not (wheel_sha == raw_sha == bundle_sha):
        raise ValueError(
            f"SHA-256 mismatch across server artifacts: wheel={wheel_sha}, raw={raw_sha}, bundle={bundle_sha}"
        )

    print(f"wheel member sha256: {wheel_sha} ({wheel_path.name}!{wheel_member})")
    print(f"raw binary sha256:   {raw_sha} ({raw_bin})")
    print(f"bundle bin sha256:   {bundle_sha} ({bundle}!{binary})")
    return wheel_sha


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    extract_parser = subparsers.add_parser("extract")
    extract_parser.add_argument("--wheel-dir", type=Path, default=Path("pkg/dcc-mcp-server-bin/wheels"))
    extract_parser.add_argument("--output", type=Path, required=True)

    bundle_parser = subparsers.add_parser("verify-bundle")
    bundle_parser.add_argument("--wheel-dir", type=Path, default=Path("pkg/dcc-mcp-server-bin/wheels"))
    bundle_parser.add_argument("--raw-bin", type=Path, required=True)
    bundle_parser.add_argument("--bundle", type=Path, required=True)

    args = parser.parse_args()
    try:
        if args.command == "extract":
            extract_and_verify(args.wheel_dir, args.output)
        else:
            verify_bundle_parity(args.wheel_dir, args.raw_bin, args.bundle)
    except Exception as exc:
        _github_error(str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
