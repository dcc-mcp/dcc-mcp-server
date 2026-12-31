# dcc-mcp-server

Standalone Rust MCP server, gateway, sidecar, and stdio-bridge runtime for the DCC-MCP ecosystem.

> **Status:** Stage 1 non-publishing preview candidate. This repository consumes
> `dcc-mcp/dcc-mcp-core` as a pinned Git dependency rather than duplicating the
> Core workspace. Production PyPI publishing and tag-based releases remain owned
> by `dcc-mcp/dcc-mcp-core` until coordinated cutover is complete.

## Architecture

- `crates/dcc-mcp-server/` — standalone Rust binary crate (`dcc-mcp-server`),
  migrated from `dcc-mcp/dcc-mcp-core` at commit
  `a84ea09a6ed7f01ba38499345ad9a7cf1ba829f0` with `workspace-hack` removed.
- `pkg/dcc-mcp-server-bin/` — binary-only `maturin` (`bindings = "bin"`) wheel
  packaging for the PyPI distribution `dcc-mcp-server` (`Requires-Python: >=3.7`),
  including the `from dcc_mcp_server import binary_path` locator helper.
- `scripts/release/` — portable archive bundler, `py3-none-*` wheel retagging
  and validation, update manifest generation, third-party license bundling,
  SHA-256 checksums, Windows artwork verification, and provenance receipts.
- `licenses/spdx/` — vendored SPDX license texts used to produce reproducible
  `THIRD_PARTY_LICENSES.txt` bundles from `Cargo.lock`.

## Pinned Core Dependency

All internal `dcc-mcp-*` crates are pinned to a single exact Git revision of
`https://github.com/dcc-mcp/dcc-mcp-core` in `Cargo.toml` and locked in
`Cargo.lock`:

- Core revision: `5ed5121622d4146c066ad586100cb74a9c163670`
- Direct crates: `dcc-mcp-http` (`default-features = false`),
  `dcc-mcp-actions`, `dcc-mcp-skills`, `dcc-mcp-protocols`, `dcc-mcp-logging`,
  `dcc-mcp-transport`, `dcc-mcp-telemetry` (optional), `dcc-mcp-catalog`,
  `dcc-mcp-capture`, `dcc-mcp-jsonrpc`, `dcc-mcp-updater`,
  `dcc-mcp-sidecar` (`default-features = false`, optional),
  `dcc-mcp-gateway` (optional), `dcc-mcp-test-utils` and `dcc-mcp-gateway-ensure` (dev).
- Sidecar lifecycle uses `sidecarkit = "0.3"` from crates.io.

## Feature Profiles

Default features match upstream: `server`, `gateway-auto`, `gateway-daemon`,
`admin`, `sentry`.

| Feature | Purpose |
| --- | --- |
| `server` | Per-DCC MCP HTTP server including stateless MCP `2026-07-28`. |
| `gateway-auto` | Embedded first-wins gateway election and sidecar failover. |
| `gateway-daemon` | Standalone `dcc-mcp-server gateway` daemon subcommand. |
| `admin` | Embedded Admin UI bundle (forwarded to enabled gateway features). |
| `mdns` | Optional LAN-local mDNS/DNS-SD discovery and advertisement. |
| `prometheus` | Optional `/metrics` Prometheus endpoint. |
| `telemetry` | Optional OpenTelemetry telemetry crate wiring. |
| `otlp-exporter` | Optional OTLP exporter for `dcc-mcp-telemetry`. |
| `tracy` | Optional local Tracy profiling via `dcc-mcp-logging/tracy`. |
| `sentry` | Optional Sentry backend reporting (no-op without `DCC_MCP_SENTRY_DSN`). |

## Local Development

Tools are pinned in `rust-toolchain.toml` and `vx.toml`; tasks live in `justfile`.

```bash
# Pre-build the pinned Core admin UI bundle (needed for isolated/Docker builds)
vx python scripts/release/prebuild_admin_ui.py

# Build release binary
vx just build-server

# Run Rust and Python tests
vx just test
vx just test-py

# Build Python 3.7+ binary-only wheel
vx just wheel
vx python scripts/release/server_wheel_tags.py retag --wheel-dir pkg/dcc-mcp-server-bin/wheels
vx python scripts/release/server_wheel_tags.py validate --wheel-dir pkg/dcc-mcp-server-bin/wheels

# License bundle, repo contract check, formatting & clippy
vx just licenses
vx just contract-check
vx just lint
```

## CI & Non-Publishing Preview Matrix

- **PR CI (`.github/workflows/ci.yml`)**: path-filtered; runs contract checks,
  Python tests, `rustfmt`, `clippy`, TLS graph check, slim/default feature
  builds, Rust tests, and CLI entry-point checks on Linux and Windows. macOS
  compile checks (`x86_64`) run on demand via the `run-macos` PR label or
  `workflow_dispatch`.
- **Non-publishing Preview (`.github/workflows/preview-release.yml`)**:
  `workflow_dispatch` only. Builds Windows (`x86_64`), Linux (`manylinux2014`
  `x86_64`), and macOS (`universal2` on `macos-15-intel`) raw binaries,
  portable `.zip` bundles, `py3-none-*` wheels (with Python 3.7+ tag
  validation), update manifests, `THIRD_PARTY_LICENSES.txt`, SHA-256 checksums,
  and provenance receipts as workflow artifacts only (no tags, no GitHub
  Releases, no PyPI uploads).
- **Release Automation (`release-please`)**: configured in
  `release-please-config.json` and `.github/workflows/release-please.yml`,
  disabled behind `vars.RELEASE_PLEASE_ENABLED == 'true'` until cutover.

The portable archives, update manifests and installed executables use the
same binary extracted from each platform wheel. Preview checks exercise
upgrade from Server 0.22.6, resolution by Core 0.22.6 and 0.22.7, and
rollback to the original Server. Each receipt records the workflow run,
Server commit, Core commit and Cargo lockfile digest.

## License

MIT — see [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party license texts
are generated during builds via `scripts/release/generate_third_party_licenses.py`.
