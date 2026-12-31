# Contributing

Thanks for helping improve `terranova`! Bug reports, ideas and pull requests are welcome on
[GitHub](https://github.com/techcode-io/terranova).

## Setup

You need [uv](https://docs.astral.sh/uv/), and [Podman](https://podman.io/docs) or Docker to build
the Linux packages.

1. Clone the repository:
   ```shell
   git clone https://github.com/techcode-io/terranova
   cd terranova
   ```
2. Install the dependencies and the pre-commit hooks:
   ```shell
   uv sync
   uv run poe env:configure
   ```

## Workflow

| Task | Command | What it does |
|---|---|---|
| Lint | `uv run poe lint` | Lints the code with `ruff`, type checks it with `ty` and verifies the license headers. Commit your changes first. |
| Format | `uv run poe fmt` | Sorts the imports and formats the code with `ruff`. |
| Test | `uv run poe test` | Runs the test suite with `pytest`. |
| Build | `uv run poe build` | Builds a standalone bundle for the current platform. |

## Documentation

The documentation site lives in `docs/` and is built with [VitePress](https://vitepress.dev/), which
needs [Node.js](https://nodejs.org/). The CLI reference is generated from the commands.

| Task | Command | What it does |
|---|---|---|
| Install | `uv run poe docs:install` | Installs the site dependencies with `npm ci`. |
| Serve | `uv run poe docs:dev` | Generates the CLI reference and serves the site with live reload. |
| Build | `uv run poe docs:build` | Generates the CLI reference and builds the site into `docs/.vitepress/dist`. |

Update the matching guide page when you change a behavior: the README only links to them.

## Before opening a pull request

- Run `uv run poe lint` and `uv run poe test`.
- Start commit titles with `build`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `test`, `chore`
  or `release`, followed by a colon: `gitlint` checks it.
