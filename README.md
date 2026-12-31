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
- [Documentation](https://techcode-io.github.io/terranova/)
- [Releases](https://github.com/techcode-io/terranova/releases)
- [Issues](https://github.com/techcode-io/terranova/issues)
- [Contact](mailto:adrien.mannocci@gmail.com)

## :rocket: Quick start

Install on Linux or macOS:

```bash
curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh
```

Or on Windows:

```powershell
irm https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.ps1 | iex
```

Add a `manifest.yml` next to the `.tf` files of a root module, in `conf/resources/app`:

```yaml
version: "1.4"

metadata:
  name: App
  description: The application servers.

# Link a shared file instead of copying it
dependencies:
  - source: providers/aws.tf
    target: 00-aws.tf

# Use an output of another root module as a variable
imports:
  - from: network
    import: vpc_id
```

Then apply every root module, in dependency order. Terraform shows each plan and asks before applying it:

```bash
terranova init
terranova apply
```

The [getting started guide](https://techcode-io.github.io/terranova/guide/getting-started) is a complete tutorial that needs no cloud account.

> The `terranova` package on PyPI is an unrelated project: use the installers above.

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

## 📖 Usage

The [documentation site](https://techcode-io.github.io/terranova/) covers every feature with examples:

- [How to install, upgrade and enable shell completion](https://techcode-io.github.io/terranova/guide/installation)
- [How to lay out resource groups](https://techcode-io.github.io/terranova/guide/resource-groups)
- [How to share configuration between groups](https://techcode-io.github.io/terranova/guide/shared-dependencies)
- [How to place the state of each group](https://techcode-io.github.io/terranova/guide/state)
- [How to plan and apply, in parallel or not](https://techcode-io.github.io/terranova/guide/plan-and-apply)
- [How to pass credentials to providers](https://techcode-io.github.io/terranova/guide/plan-and-apply#credentials-and-environment-variables)
- [How to import variables across groups](https://techcode-io.github.io/terranova/guide/imports)
- [How to scope a run to what changed](https://techcode-io.github.io/terranova/guide/auto-scope)
- [How to define a runbook](https://techcode-io.github.io/terranova/guide/runbooks)
- [How to pin the Terraform or OpenTofu version](https://techcode-io.github.io/terranova/guide/engines)
- [How to generate documentation](https://techcode-io.github.io/terranova/guide/generated-docs)
- [How to move a group along with its state](https://techcode-io.github.io/terranova/guide/moving)
- [How to migrate manifests to the latest version](https://techcode-io.github.io/terranova/guide/resource-groups#upgrade-manifests)

It also has [recipes](https://techcode-io.github.io/terranova/recipes/) for common problems (plans on pull requests, drift detection,
gradual upgrades...), migration guides [from plain Terraform](https://techcode-io.github.io/terranova/migration/from-terraform) and
[from Terragrunt](https://techcode-io.github.io/terranova/migration/from-terragrunt), and the [CLI](https://techcode-io.github.io/terranova/reference/cli) and
[manifest](https://techcode-io.github.io/terranova/reference/manifest) references.

## :heart: Contributing

If you find this project useful here's how you can help, please click the :eye: **Watch** button to avoid missing
notifications about new versions, and give it a :star2: **GitHub Star**!

You can also contribute by:

- Sending a [Pull Request](https://github.com/techcode-io/terranova/pulls) with your awesome new features and bug fixed.
- Be part of the community and help resolve [Issues](https://github.com/techcode-io/terranova/issues).

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) to set up the project and check your changes before opening a pull request.

## 🧾 License

The `terranova` project is free and open-source software licensed under the Apache-2.0 license.
