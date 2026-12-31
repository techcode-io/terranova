---
description: Why terranova exists, what it adds to Terraform and OpenTofu, and how it compares to plain Terraform and Terragrunt.
---

# Why terranova

One large Terraform state is slow to plan and risky to change. Splitting it into many small root
modules fixes that, and brings new chores: copying providers and backends around, choosing a
state key for each one, passing outputs between them, remembering the order, and finding out
which ones a pull request affects.

Terranova takes over those chores and nothing else:

- **Your code stays plain Terraform.** The `.tf` files hold no terranova syntax. What it needs
  to know lives in a `manifest.yml` beside them, so it doesn't depend on how the Terraform
  language evolves.
- **You choose the layout.** Groups nest at any depth: by team, by environment, by region.
- **Terraform does the work.** Terranova runs the `terraform` or `tofu` binary; it doesn't
  replace planning, providers or state.
- **Sharing doesn't require a module.** A shared file is linked into the groups that declare it.
  Modules still work where they fit.

## Compared to other approaches

| | Plain Terraform | Terragrunt | Terranova |
|---|---|---|---|
| Unit | root module | directory with a `terragrunt.hcl` | directory with a `manifest.yml` |
| Extra configuration | none | HCL, with functions and includes | YAML, declarative only |
| Share a provider or backend | copy or link by hand | `generate`, `include` | linked from `shared` |
| State location per unit | set by hand | `path_relative_to_include()` in the backend configuration | derived from the path |
| Outputs of another unit | `terraform_remote_state`, or by hand | `dependency` | `imports` |
| Placeholder outputs before the first apply | no | `mock_outputs` | no |
| Run many units in order | no | `run --all` | every command, without a path |
| Limit to what changed in git | no | `--filter-affected` | `--auto-scope` |
| Same configuration, many instances | modules | units and stacks sharing a source | modules, or shared files |
| Run scripts around an apply | no | before, after and error hooks | runbooks, started explicitly |

Checked against the Terragrunt 1.2 documentation. Spotted a mistake? Please
[open an issue](https://github.com/techcode-io/terranova/issues).

## When to pick something else

- **A handful of root modules**, rarely changed together: plain Terraform is enough.
- **The same stack stamped out many times** with different inputs, or a need for hooks and mocked
  outputs: Terragrunt has more to offer.

Terranova fits best when you have many *different* root modules that share providers, conventions
and a few outputs, and you want them to remain ordinary Terraform.

## Origin

Terranova is a fork of [elastic/terranova](https://github.com/elastic/terranova), maintained and
developed by [techcode.io](https://techcode.io) under the Apache-2.0 license.
