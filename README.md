<h1 align="center">Terranova</h1>

<p align="center">
  <i align="center">Terranova is a thin wrapper for Terraform and OpenTofu that provides extra tools and logic to handle configurations at scale.</i>
</p>

> **Note**: This is a fork of [elastic/terranova](https://github.com/elastic/terranova) maintained and developed by [techcode.io](https://techcode.io).<br>
> See the [original repository](https://github.com/elastic/terranova) for the upstream source.

<h4 align="center">
  <a href="https://github.com/techcode-io/terranova/actions/workflows/ci.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/techcode-io/terranova/ci.yml?branch=main&label=ci&style=flat-square" alt="continuous integration" style="height: 20px;">
  </a>
  <a href="https://github.com/techcode-io/terranova/graphs/contributors">
    <img src="https://img.shields.io/github/contributors-anon/techcode-io/terranova?color=yellow&style=flat-square" alt="contributors" style="height: 20px;">
  </a>
  <a href="https://opensource.org/licenses/Apache-2.0">
    <img src="https://img.shields.io/badge/apache%202.0-blue.svg?style=flat-square&label=license" alt="license" style="height: 20px;">
  </a>
  <br>
</h4>

- [Source](https://github.com/techcode-io/terranova)
- [Documentation](https://github.com/techcode-io/terranova)
- [Issues](https://github.com/techcode-io/terranova/issues)
- [Contact](mailto:adrien.mannocci@gmail.com)

## :package: Prerequisites

- [uv](https://docs.astral.sh/uv/) for build system.
- [Podman](https://podman.io/docs) for container packaging.

## :sparkles: Features

- Ability to share terraform configuration without modules.
- Ability to define arbitrary resource layout.
- Ability to auto-generate documentation using metadata attached to resource definition.
- Ability to execute runbooks to interact with resources.
- Ability to import variables between resource group.
- Ability to run commands across resource groups in parallel, honoring dependency order.
- Ability to pin either Terraform or OpenTofu as the engine, per resource group.
- Ability to move a resource group along with its backend state.

## :dart: Motivation

- We needed a way to manage resources as code at scale.
- The solution should leverage terraform to avoid re-implementing the wheel.
- The solution shouldn't leverage the terraform configuration DSL to add features since it can change.

## :hammer: Workflow

### Setup

The following steps will ensure your project is cloned properly.

1. Clone repository:
   ```shell
   git clone https://github.com/techcode-io/terranova
   cd terranova
   ```
2. Install dependencies and setup environment:
   ```shell
   uv sync
   uv run poe env:configure
   ```

### Lint

- To lint you have to use the workflow.

```bash
uv run poe lint
```

- It will lint the project code using `ruff` and type check it using `ty`.

### Format

- To format you have to use the workflow.

```bash
uv run poe fmt
```

- It will format the project code using `black` and `isort`.

## 📖 Usage

### How to install (Linux and macOS)

```bash
curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh

# Pin a version
curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh -s -- --version 0.7.2
```

The script installs the `.deb`/`.rpm` package on Linux (under `/opt/terranova`, symlinked
into `/usr/bin/terranova`) and the tarball on macOS. See `contrib/install.sh --help` for
`--prefix` and `--bin-dir`.

### How to install (Windows)

```powershell
irm https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.ps1 | iex
```

The script extracts the release zip into `%LOCALAPPDATA%\terranova` and adds it to your user
`PATH`. To pin a version or change the directory, download the script and run
`./install.ps1 -Version 0.7.2 -Prefix C:\tools\terranova`.

Terranova links shared dependencies with symbolic links during `init`, which Windows only
allows with Developer Mode enabled (Settings > System > For developers) or from an elevated
shell. Runbook entrypoints run without a shell, so use an `.exe` or `.cmd`, or name an
interpreter explicitly, rather than a `.sh` script.

### How to upgrade

```bash
# Upgrade to the latest release
terranova self update

# Pin a version, without the confirmation prompt
terranova self update --version 0.11.0 --yes

# Only check: exits with code 1 when an update is available (e.g. in CI)
terranova self update --check
```

- The release asset is verified against the release's `SHA256SUMS` before anything is replaced.
- macOS: the new tarball is extracted next to the current install, then swapped in, so a failed
  update leaves the previous version in place; the `--bin-dir` symlink keeps working.
- Linux: the `.deb`/`.rpm` package is installed with the same package manager as the install
  script, through `sudo` when not run as root.
- Windows: the current files are moved aside and the new ones extracted in their place; the
  old files are removed by a later run, once they are an hour old.
- `--version` may pin an older release: the package manager is then told to allow the downgrade.
- Downloads go through `HTTPS_PROXY`/`HTTP_PROXY` when set, except for hosts in `NO_PROXY`
  (engine downloads too).
- An install directory you can't write to fails with a hint to re-run with `sudo` (or as
  administrator). Installs made with `pip`/`uv`, or run from source, aren't updated: upgrade
  them with the tool that installed them.
- Releases published before `self update` existed have no `SHA256SUMS` and can't be installed
  with it: use the install script for those.

### Shell completion

`terranova completion <bash|zsh|fish>` prints a completion script that completes commands,
options, resource group paths and runbook names (using `--conf-dir`/`TERRANOVA_CONF_DIR`).

The Linux `.deb`/`.rpm` packages install the scripts system-wide. Otherwise, enable it manually:

```bash
# bash (~/.bashrc)
eval "$(terranova completion bash)"

# zsh (~/.zshrc)
eval "$(terranova completion zsh)"

# fish
terranova completion fish > ~/.config/fish/completions/terranova.fish
```

The macOS tarball also ships pre-generated scripts in its `completions/` directory.

### Define an arbitrary resource layout

- `terranova` rely on the concept of resource groups.
- You can define as many resource groups as you want.
- The base layout should contain the directory `resources` and `shared`.
- The `resources` directory contains resource groups.
- The `shared` directory contains any sharable resource that will be symlink if defined as dependency.
- A resource group is defined when a `manifest.yml` is present.
- By default, `terranova` will look for a `conf` directory in the working directory that contain both above directories.

```
conf
├── resources
│   ├── resource_group_1
│   │   ├── runbooks
│   │   │   └── pyinfra.py
│   │   ├── main.tf
│   │   └── manifest.yml
│   └── resource_group_2
│       ├── main.tf
│       └── manifest.yml
└── shared
    ├── providers
    │   └── github.tf
    └── config.tf
```

- `terranova` will rely on the layout to apply change using terraform.
- In the above case, running `terranova apply resource_group_1` will run `terraform` on resources present in that directory.
- `terranova` supports any depth within the layout.
- This allows you to reflect any structure.

### How to get start

- Create a new directory in `conf/resources`.
- Create a new `manifest.yml` file with the following content.

```yaml
version: "1.2"

metadata:
  name: Terranova Hello World
  description: Hello World
  url: https://github.com/techcode-io/terranova
  contact: mailto:adrien.mannocci@gmail.com
```

- Define any resource using standard `terraform` configuration.
- Add metadata on each resource to allow auto-generate documentation.

```terraform
/*
@attr-name attr-value
*/
data "null_data_source" "values" {
  inputs = {}
}

/*
@attr-name attr-value
*/
resource "null_resource" "foobar" {}
```

- You can now run `terranova init <resource_group_name>` and `terranova apply <resource_group_name>`.

### How to define shared dependencies.

- In some case, we need to share common terraform configuration or scripts across many resource group.
- It's possible to define dependencies in the manifest and symlink them in any resource group.
- Those common resources should be defined in the `shared` directory.
- All symlink are maintained by `terranova` and are updated when the `terranova init` command is run.

```yaml
# Supported since 1.0 manifest version.
---
dependencies:
  - source: providers/github.tf # Which file or directory to symlink.
    target: 00-github-provider.tf # Where to symlink the file or directory.
```

### How the state of each resource group is placed.

- Resource groups usually share one backend, often through a shared dependency, so `terranova init` gives each one its own state location, derived from its path in the `resources` directory (e.g. `network/vpc`).
- The backend is detected from the `backend`/`cloud` block of the resource group's `.tf`/`.tf.json` files, and the location is passed as `-backend-config`:

| Backend | Derived setting |
| --- | --- |
| `s3`, `azurerm`, `cos`, `oss` | `key=network/vpc` |
| `gcs` | `prefix=network/vpc` |
| `consul` | `path=network/vpc` |
| `pg` | `schema_name=network_vpc_<hash>` |
| `kubernetes` | `secret_suffix=network-vpc-<hash>` |
| none, `local` | Nothing: the state already lives in the resource group directory. A warning if a shared block sets a `path`. |
| `cloud`, `remote` | Nothing: the workspace is selected by the `workspaces` block (or `TF_WORKSPACE`). A warning if a shared block pins a single workspace `name`. |
| `http` | Nothing: set a distinct `address` per resource group. A warning if it's missing or comes from a shared block. |
| Others | Nothing, and a warning: set a distinct location per resource group yourself. |

- When the path isn't a valid name for the backend, it's adjusted and suffixed with a short hash of the path, so two resource groups never share a location.
- A setting already present in the resource group's own backend block takes precedence over the derived one. One from a shared dependency doesn't, since every resource group would get it.
- If several resource groups initialized together end up with the same state location (e.g. copies of a backend block with the same `key`), a warning names them.
- Files are read as `terraform` does: hidden files are ignored, and a backend in an override file (`override.tf`, `*_override.tf`) replaces the original one. For a resource group pinned to the `opentofu` engine, `.tofu`/`.tofu.json` files are read too, each hiding the `.tf` one of the same name.
- If a file declaring a `backend`/`cloud` block can't be parsed, `init` fails for that resource group rather than guessing. Files that don't declare one aren't parsed.
- Nothing is derived with `--no-backend`.
- Parsing relies on a compiled HCL grammar, cached in `~/.terranova/cache` (compiled at each run without a home directory).

### How to define runbook.

- In some case, we need to interact with terraform resources using specific tooling.
- It's possible to define a runbook in the manifest and invoke arbitrary tools.
- It's also possible to interact with `terranova` to extract information using [`outputs`](https://developer.hashicorp.com/terraform/language/values/outputs).

```yaml
# Supported since 1.1 manifest version.
---
runbooks:
  - name: "<runbook_name>" # Used as argument in the command
    entrypoint: "<tool_entrypoint>" # Tool to invoke
    workdir: "<working_directory>" # Optional: Used to navigate in sub-directories.
    args:
      - <arguments> # List of arguments to pass
    env:
      - name: PATH # Inherit environment value
      - name: FOO # Override or define environment value
        value: bar
```

### How to import variables across resource groups.

- In some case, we need to interact across many resource groups and need to import variables from a resource group to another one.
- It's possible to define imports in the manifest.

```yaml
# Supported since 1.2 manifest version.
---
imports:
  - from: "<resource_group_path>" # Relative resource group path
    import: "<output_variable>" # Name of the output variable to import
    as: "<working_directory>" # Optional: Name of the input variable to map to.
```

- A resource group can also import from itself (`from` pointing at its own path), so a
  [runbook](#how-to-define-runbook) can consume the outputs of the group's own resulting
  state - for example a post-apply smoke test or a bootstrap step. This self-import is only resolved when
  the runbook actually runs, from the state that resulted from the group's own apply; it's never fed into
  `plan`, `apply`, `destroy`, `taint`, `untaint` or `define` for that same group, since its own output
  can't be resolved before (or during) its own apply. If the output isn't there yet (e.g. the group hasn't
  been applied), the runbook fails with a clear error instead of hanging or crashing.
- A cyclic `imports` chain between two or more distinct resource groups is still rejected with an error -
  only a self-import is exempt.

### How to pin the terraform/OpenTofu version.

- By default, `terraform` is looked up on the `PATH`.
- It's possible to pin the engine and its version per resource group in the manifest, either `terraform` or `opentofu`.
- An exact version is downloaded from the engine's official releases (HashiCorp's `releases.hashicorp.com` for `terraform`, OpenTofu's GitHub releases for `opentofu`), verified against the published SHA-256 checksums and cached in `~/.terranova/engines/<engine>/<version>/`.
- `latest` is looked up at most once every 24 hours (the answer is kept in `~/.terranova/engines/<engine>/.latest.json`), so runs stay consistent and keep working offline with a previously installed version. `terraform` uses HashiCorp's checkpoint API; `opentofu` uses GitHub's releases API, which is rate-limited for unauthenticated requests — the 24-hour cache keeps that lookup rare.
- With `plan` and `apply`, distinct versions are downloaded in parallel before any resource group runs.

```yaml
# Supported since 1.4 manifest version.
---
version: "1.4"
engine:
  name: terraform # `terraform` or `opentofu`.
  version: "1.9.5" # Exact version, `latest` for the newest stable one, or `system` to use the `PATH` lookup.
```

- Downloads are available for Linux, macOS and Windows (amd64 and arm64).
- Runbooks of that resource group also get the pinned binary first on their `PATH`. Without an `engine` block, or with `system`, they keep the system `PATH` (looking up `terraform` or `tofu` depending on `engine.name`).

### How to migrate manifests to the latest version.

- `terranova migrate [path] [--dry-run] [--auto-scope]` upgrades every `manifest.yml` under the conf dir (or under `path`, or those touched by the current git diff with `-A`) to the latest manifest version in one run.
- Comments, key order and quoting are preserved. A manifest is validated before and after the rewrite, and an invalid one is reported and left untouched while the others are still migrated (the command then exits with code 1).
- Manifests already at the latest version are skipped, so the command is safe to re-run.
- Manifests older than 1.4 have no `engine` block. When at least one needs it, `migrate` asks once which one to add for all of them: `terraform` or `opentofu` (or `skip` to add none), then `system` (the default), `latest` or an exact version. Without an interactive terminal the defaults (`terraform` / `system`) are used. An existing `engine` block is never changed.
- `--dry-run` reports what would change without writing anything.

### How to move a resource group.

- The state location of a resource group is derived from its path relative to the resources directory (see
  [above](#how-the-state-of-each-resource-group-is-placed), e.g. the `key` in `s3` or the `prefix` in `gcs`), so
  moving the directory alone would point it at a new, empty state and `plan` would propose to create everything again.
- `terranova mv <source> <destination> [--dry-run] [--yes]` moves the group and its state together, both paths being
  relative to the resources directory:
  1. It checks that `<source>` is an initialized resource group (its dependencies linked), neither nested in a group
     nor containing one nor reached through a link, that `<destination>` doesn't exist and isn't inside a resource
     group, and that it isn't reached through a link either. It also checks the paths terraform can't check itself:
     the runbooks of `<source>` mustn't use a `..` path leading elsewhere from `<destination>` (seen from where they
     run, `runbooks/<workdir>`), nor may the move break one of its links, and no other group, local module or shared
     file may reference files inside `<source>` through a relative path (e.g. a local module source, a runbook
     `workdir`, a dependency `source`) or a link. Then it checks that the plan of `<source>` reports no changes in any
     workspace it has a state in (`default` if none) and, unless the group uses the default local backend (its state
     then moves with the directory), that no state exists at the new location in any workspace, so none is ever
     overwritten.
     Nothing is changed until then.
  2. It moves the files, with `git mv` when they're tracked by git (the history is kept), a plain rename otherwise, and
     points every `imports[].from` targeting `<source>` at `<destination>`, changing nothing else in those files.
  3. It tries the group at its new location: `init` (shared dependency links recreated for the new depth) with the
     state still at the old location, then `plan`, which must still report no changes. Terraform resolves every path of the
     group itself, so one the move breaks (`file("../x")`, a module `source`...) fails the trial: everything is then put
     back as it was, and the move is refused.
  4. It runs `init -migrate-state` with the new location, which copies the state of every workspace from the old one,
     whatever the backend (`s3`, `gcs`, `azurerm`...).
  5. It checks that the plan of `<destination>` still reports no changes, in those same workspaces.
- When the state location isn't derived from the path (set in the group's own backend block, selected by the workspace of
  `cloud`/`remote`, a local state...), there's nothing to migrate: the state stays where it is (or moves with the
  directory when it's inside), steps 4 and 5 and the check of the new location being skipped.
- Each workspace the group has a state in is planned as `TF_WORKSPACE=<workspace> terranova plan` would: the imports are read from the same
  workspace of the groups imported from, which must therefore have it.
- If the state migration or a later step fails or is interrupted, the commands restoring the previous layout are
  printed.
- A manifest that can't be read is skipped when looking for imports to rewrite, with a warning: update its imports by
  hand if it points at `<source>`. One that imports from `<source>` but can't be rewritten (e.g. a duplicate key) stops
  the move before anything changes.
- The state at the old location is left in place: delete it once you're satisfied with the move. With the default local
  backend there's no such copy: the only state is in the moved directory.
- Other groups aren't planned: except for dependencies and links, their references to files inside `<source>` are
  looked for in their text, so one computed by terraform (e.g. with `join()`) can be missed, and one in a comment stops
  the move.
- The scripts run by the runbooks of `<source>` aren't checked, only the manifest: update any `../` path they use by
  hand. A reminder is shown when the group has runbooks.
- A group whose state isn't where `init` places it (e.g. its directory was renamed by hand) is refused: run
  `terranova init <source> --migrate-state` first.
- A `terraform_remote_state` data source reading the state of `<source>` by its location isn't detected: point it at
  the new one by hand.
- Without `--yes`, the move is confirmed first, and terraform asks again before copying the state; `--yes` answers both,
  for non-interactive use.
- `--dry-run` shows the move, the state location change and the manifests whose imports would be rewritten, without running
  terraform or changing anything.
- Until the move is merged, a pipeline or a teammate still applying from the old path writes to the old location: move a
  group in a dedicated pull request, and pause the applies on that group meanwhile.

### How to manage cached engine versions.

- `terranova runtime ls [--engine terraform|opentofu]` lists the versions cached under `~/.terranova/engines/`, their size on disk, and whether a manifest under the conf dir still pins them.
- `terranova runtime install <version> [--engine terraform|opentofu]` downloads, verifies and caches a version ahead of time (for CI images or offline use) without needing a manifest. A no-op if the version is already cached.
- `terranova runtime rm <version> [--engine terraform|opentofu] [--force]` removes one cached version; refuses if a manifest under the conf dir still pins it, unless `--force` is passed.
- `terranova runtime prune [--dry-run]` removes every cached version not pinned by any manifest under the conf dir.
- `version: system` is never listed, installed or removed, since nothing is cached for it.
- Unlike every other command, `terranova runtime ...` works without an existing `--conf-dir`; when it isn't given or doesn't exist, no manifest is considered pinned.

### How to run commands across resource groups in parallel.

- By default, `terranova` runs with `--strategy sequential`: one resource group after another.
- `plan`, `apply`, `fmt` and `validate` also accept `--strategy parallel` to run independent resource
  groups concurrently instead.
- Use `--group-concurrency <n>` to cap how many resource groups run at once under `--strategy parallel`
  (defaults to the number of CPU cores if unset). This is distinct from `--parallelism`, which limits terraform's
  own resource-level concurrency inside a single invocation.
- Use `--fail-at-end` to let unaffected resource groups keep running after a failure instead of stopping
  the whole run immediately.

```bash
terranova plan --strategy parallel --group-concurrency 4
terranova apply --strategy parallel --auto-approve --fail-at-end
```

- For `plan` and `apply`, execution order still honors dependencies declared through manifest
  [`imports`](#how-to-import-variables-across-resource-groups): resource groups are grouped into
  topological "waves", where every group in a wave has all its dependencies satisfied by earlier waves.
  `--strategy parallel` runs a wave's groups concurrently and waits for the whole wave to finish before
  starting the next one; `--strategy sequential` runs the same waves flattened, one group at a time.
  A cyclic `imports` chain is rejected with an error before anything runs.
- `fmt` and `validate` don't resolve `imports`, so there's no dependency ordering to respect: every
  discovered resource group is treated as a single wave and is safe to run concurrently with every other.
- `apply --strategy parallel` requires `--auto-approve` (or applying a saved `.tnplan` file): running
  several `terraform apply` processes at once means none of them can fall back to an interactive
  approval prompt.

### How to scope a run to what changed.

- `plan`, `apply`, `destroy` and `docs` accept `--auto-scope` (`-A`) to only target the resource groups
  affected by your current git changes, instead of passing an explicit `path`.
- The changes considered are the working tree and staged changes compared to `HEAD`, plus untracked
  files (respecting `.gitignore`).
- Each changed file is mapped to its nearest ancestor directory containing a `manifest.yml`; a change
  outside any resource group is ignored, and several changes in one group select it only once.
- A change below the `shared` directory selects every resource group whose manifest `dependencies` reference
  it: a `source` that is a directory matches any file inside it.
- With `--base <ref>` (e.g. `--base origin/main`), changes are compared to the merge base of `<ref>` and
  `HEAD` instead of `HEAD`. Commits already made on the branch are included, along with staged, unstaged and
  untracked changes. This is what you want in CI, where the working tree is clean. `--base` requires
  `--auto-scope`, and the history must be available (e.g. `fetch-depth: 0` on a CI checkout).
- With `--include-dependents` (`plan` and `apply` only), resource groups that import from a selected one,
  directly or through a chain of imports, are added to the run and ordered after their sources. Without it, a
  change in a group that others import from doesn't select them, so their plan can go stale. It is not
  available for `destroy`, which should never widen its scope implicitly.
- It can't be combined with an explicit `path` (or, for `apply`, a `.tnplan` file), and it must be run
  from inside a git repository.
- With `docs`, the docs directory isn't wiped first, so documentation of groups outside the scope is kept.

```bash
terranova plan --auto-scope
terranova apply -A --auto-approve
terranova plan -A --base origin/main
terranova plan -A --base origin/main --include-dependents
```

- To apply exactly what was planned, combine it with `plan --out`: the saved `.tnplan` file only contains
  the scoped resource groups, and `apply` takes its targets from that file. Don't pass `--auto-scope` to
  `apply` in that case, it can't be combined with a plan file.

```bash
terranova plan --auto-scope --out changes.tnplan
terranova apply changes.tnplan
```

### How to regenerate the documentation.

- Run the following command `terranova docs`.

### How to apply configuration changes.

- Run the following command `terranova apply <path>`.

### How to import a resource.

- Run the following command `terranova import <path> <resource_address> <identifier>`.
- The [`import`](https://developer.hashicorp.com/terraform/cli/import) terraform command is used under the hood.

## :heart: Contributing

If you find this project useful here's how you can help, please click the :eye: **Watch** button to avoid missing
notifications about new versions, and give it a :star2: **GitHub Star**!

You can also contribute by:

- Sending a [Pull Request](https://github.com/techcode-io/terranova/pulls) with your awesome new features and bug fixed.
- Be part of the community and help resolve [Issues](https://github.com/techcode-io/terranova/issues).

## 🧾 License

The `terranova` project is free and open-source software licensed under the Apache-2.0 license.
