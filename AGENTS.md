# Repository Contract (`dcc-mcp-server`)

- **Single source of truth**: this `AGENTS.md` defines repository conventions.
  Keep root files minimal and pass `scripts/ci/check_repo_contract.py`.
- **Toolchain**: Rust is pinned in `rust-toolchain.toml` (`1.95.0`); other dev
  tools live in `vx.toml` (`[tools]` only — no `[scripts]`). Tasks live in
  lowercase `justfile`.
- **Pinned Core dependency**: consume `dcc-mcp/dcc-mcp-core` via exact Git
  revision in `Cargo.toml` and lock in `Cargo.lock`. Do not vendor or duplicate
  Core source crates or reintroduce `workspace-hack`.
- **Packaging compatibility**: preserve `dcc-mcp-server` PyPI distribution
  name, `Requires-Python: >=3.7`, `py3-none-*` binary-only wheel tags,
  `from dcc_mcp_server import binary_path`, CLI flags, feature profiles, and
  update manifest JSON schema.
- **Release safety**: keep all workflows non-publishing until coordinated
  cutover. Do not commit build artifacts, logs, generated wheels, or local
  environment paths.
- **Language & commits**: English code, comments, commit messages
  (Conventional Commits), and PR titles/descriptions.
