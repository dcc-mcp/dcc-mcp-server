#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

cargo_home="${CARGO_HOME:-$HOME/.cargo}"
mkdir -p "$cargo_home"

# Mount host CARGO_HOME so the pinned dcc-mcp-core git checkout (including
# any pre-built admin-ui bundle) and Cargo cache are reused inside manylinux2014.
docker run --rm \
  -v "$PWD:/io" \
  -v "$cargo_home:/cargo-home" \
  -e CARGO_HOME=/cargo-home \
  -e DCC_MCP_ADMIN_UI_PREBUILT=1 \
  -e CARGO_TARGET_DIR=/io/target-manylinux2014 \
  -w /io/pkg/dcc-mcp-server-bin \
  ghcr.io/pyo3/maturin:v1.13.3 \
  build --release --locked --manylinux 2014 --out wheels

if command -v sudo >/dev/null 2>&1; then
  sudo chown -R "$(id -u):$(id -g)" pkg/dcc-mcp-server-bin/wheels
fi
