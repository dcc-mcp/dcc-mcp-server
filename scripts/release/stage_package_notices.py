#!/usr/bin/env python3
"""Stage repository legal notices into standalone Python package roots."""

from __future__ import annotations

from pathlib import Path
import shutil

# Maturin auto-discovers LICENSE/NOTICE only in the pyproject.toml directory
# (placing them under dist-info/licenses/), so stage those into the package
# root without duplicating them inside the Python module directory. Stage the
# generated third-party notice texts into both locations.
LICENSE_FILES = ("LICENSE", "NOTICE")
NOTICE_FILES = ("THIRD_PARTY_NOTICES.txt", "THIRD_PARTY_LICENSES.txt")
PYPROJECT_ROOT = Path("pkg/dcc-mcp-server-bin")
PACKAGE_ROOTS = (
    PYPROJECT_ROOT,
    Path("pkg/dcc-mcp-server-bin/python/dcc_mcp_server"),
)


def _copy_files(root: Path, destination_root: Path, names: tuple[str, ...]) -> None:
    for name in names:
        source = root / name
        if not source.is_file():
            raise FileNotFoundError(f"repository notice not found: {source}")
        destination_root.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination_root / name)


def stage(root: Path) -> None:
    """Copy root license and notice files into the Maturin package layout."""
    _copy_files(root, root / PYPROJECT_ROOT, LICENSE_FILES)
    for package_root in PACKAGE_ROOTS:
        _copy_files(root, root / package_root, NOTICE_FILES)


def main() -> int:
    """Stage package notices from the current repository root."""
    stage(Path.cwd().resolve())
    print(f"staged {len(NOTICE_FILES)} legal notice files into {len(PACKAGE_ROOTS)} package roots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
