# Task runner for dcc-mcp-server

default:
    @just --list

# Build debug binary
build:
    cargo build -p dcc-mcp-server

# Build release binary for current platform
build-server:
    cargo build --release --locked -p dcc-mcp-server

# Build macOS universal2 binary
[unix]
build-server-universal:
    #!/usr/bin/env sh
    set -eu
    rustup target add x86_64-apple-darwin aarch64-apple-darwin 2>/dev/null || true
    cargo build --release --locked -p dcc-mcp-server --target x86_64-apple-darwin
    cargo build --release --locked -p dcc-mcp-server --target aarch64-apple-darwin
    lipo -create -output dcc-mcp-server-macos-universal2 \
        target/x86_64-apple-darwin/release/dcc-mcp-server \
        target/aarch64-apple-darwin/release/dcc-mcp-server
    echo "Built: dcc-mcp-server-macos-universal2"

# Run Rust tests
test:
    cargo test --locked -p dcc-mcp-server

# Run Python packaging and locator tests
test-py:
    python -m pytest tests/

# Check formatting and clippy lints
lint:
    cargo fmt --all -- --check
    cargo clippy --locked -p dcc-mcp-server --all-targets -- -D warnings

# Format Rust sources
fmt:
    cargo fmt --all

# Check Linux server dependency graph stays free of OpenSSL / native-tls
[unix]
tls-graph-check target="x86_64-unknown-linux-gnu":
    bash scripts/ci/check_server_binary_tls_graph.sh {{target}}

# Generate third-party license bundle from Cargo.lock and SPDX corpus
licenses output="THIRD_PARTY_LICENSES.txt":
    python scripts/release/generate_third_party_licenses.py --output {{output}}

# Stage third-party legal notices into pkg/dcc-mcp-server-bin
stage-notices:
    python scripts/release/stage_package_notices.py

# Build binary-only Python 3.7+ wheel (reuses target/release when built)
[working-directory('pkg/dcc-mcp-server-bin')]
wheel out="wheels":
    maturin build --release --locked --out {{out}}

# Enforce repository layout contract
contract-check:
    python scripts/ci/check_repo_contract.py
