---
description: Install, pin, upgrade and enable shell completion for terranova on Linux, macOS and Windows.
---

# Installation

Terranova is a standalone program: you don't need Python to run it.

::: danger Not the PyPI package
The `terranova` package on PyPI is an unrelated project. Don't `pip install terranova`: use
one of the installers below.
:::

## Linux and macOS

```bash
curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh

# Pin a version
curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh -s -- --version 0.11.0
```

- On Linux, the script installs the `.deb` or `.rpm` package, through `sudo` when needed, under
  `/opt/terranova` with a link at `/usr/bin/terranova`.
- On macOS, it extracts the tarball. Choose where with `--prefix` and `--bin-dir`.

## Windows

```powershell
irm https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.ps1 | iex
```

- The script extracts the release into `%LOCALAPPDATA%\terranova` and adds it to your user
  `PATH`. To pin a version or change the directory, download the script and run
  `./install.ps1 -Version 0.11.0 -Prefix C:\tools\terranova`.
- `terranova init` creates symbolic links, which Windows only allows with Developer Mode
  enabled (Settings > System > For developers) or from an elevated shell.

## Verify a download

Releases carry a build attestation, which the [GitHub CLI](https://cli.github.com/) can check:

```bash
gh attestation verify <file> --repo techcode-io/terranova
```

## Upgrade

```bash
# Upgrade to the latest release
terranova self update

# Pin a version, without the confirmation prompt
terranova self update --version 0.11.0 --yes

# Only check: exits with code 1 when an update is available
terranova self update --check
```

- The asset is verified against the `SHA256SUMS` of the release before anything is replaced.
- On Linux, the package goes through the package manager, with `sudo` when not run as root. On
  macOS and Windows the files are swapped in place.
- `--version` can also go back to an older release, as long as it has a `SHA256SUMS` file. For
  releases without one, use the install script.
- An install directory you can't write to fails with a hint to run the command again with
  `sudo`, or as administrator.
- Copies run from source or installed with a Python tool aren't updated: use that tool.
- Downloads honor `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY`, engine downloads included.

## Shell completion

Completion covers commands, options, resource group paths and runbook names. The Linux packages
install it system-wide. Otherwise:

::: code-group

```bash [bash]
# ~/.bashrc
eval "$(terranova completion bash)"
```

```bash [zsh]
# ~/.zshrc
eval "$(terranova completion zsh)"
```

```bash [fish]
terranova completion fish > ~/.config/fish/completions/terranova.fish
```

:::

The macOS tarball also ships the scripts in its `completions/` directory.
