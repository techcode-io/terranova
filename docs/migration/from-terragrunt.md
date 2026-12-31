---
description: Map Terragrunt units, dependencies, remote_state and run --all to their terranova equivalents.
---

# Coming from Terragrunt

[Terragrunt](https://docs.terragrunt.com/) and terranova both run many root modules in order.
Terragrunt wraps them in its own HCL configuration, usually around a versioned module. Terranova
keeps the Terraform files in place and adds a small YAML manifest.

## Should you switch?

Switch if your units are mostly **different** from each other and you want plain Terraform files,
with little to learn on top.

Stay if you rely on what terranova doesn't have:

- mocked outputs to plan before a first apply (`mock_outputs`);
- hooks around each command: [runbooks](/guide/runbooks) are started explicitly;
- the same module instantiated many times through `terraform { source }`, and stacks;
- functions and logic in the wrapper's configuration.

## Cheat sheet

| Terragrunt | Terranova |
|---|---|
| Unit: a directory with `terragrunt.hcl` | Resource group: a directory with `manifest.yml` |
| `terraform { source = "..." }` | `.tf` files in the group, calling a module if needed |
| `inputs = { ... }` | `terraform.tfvars` |
| `include` and `generate` for a provider | [`dependencies`](/guide/shared-dependencies) |
| `remote_state` with `path_relative_to_include()` | [Derived from the path](/guide/state) |
| `dependency "vpc"` and `dependency.vpc.outputs.id` | [`imports`](/guide/imports) |
| `terragrunt run --all plan` | `terranova plan` |
| `--parallelism` | `--strategy parallel --group-concurrency` |
| `--filter-affected` | [`--auto-scope --base origin/main`](/guide/auto-scope) |
| `after_hook` | [`runbooks`](/guide/runbooks), run explicitly |

`terragrunt run --all apply` adds `-auto-approve` by itself. `terranova apply` asks for each group
unless you pass `--auto-approve`.

## Example

::: code-group

```hcl [Terragrunt]
# live/app/terragrunt.hcl
include "root" {
  path = find_in_parent_folders("root.hcl")
}

terraform {
  source = "../../modules/app"
}

dependency "network" {
  config_path = "../network"
}

inputs = {
  vpc_id = dependency.network.outputs.vpc_id
  size   = "small"
}
```

```yaml [Terranova: manifest.yml]
# conf/resources/app/manifest.yml
version: "1.4"

metadata:
  name: App
  description: The application servers.

dependencies:
  - source: aws.tf
    target: 00-aws.tf
  - source: backend.tf
    target: 00-backend.tf

imports:
  - from: network
    import: vpc_id
```

```hcl [Terranova: terraform.tfvars]
# conf/resources/app/terraform.tfvars
# The .tf files of modules/app are next to it
size = "small"
```

:::

## Migrate a unit

1. Create the group and copy the `.tf` files of the module into it. Terragrunt runs the module as
   the root module, so **resource addresses don't change**. If you call the module from a `module`
   block instead, they do, and you need
   [`moved` blocks](https://developer.hashicorp.com/terraform/language/modules/develop/refactoring).
2. Turn `inputs` into `terraform.tfvars`, and `dependency` blocks into `imports`.
3. Give the group its own backend block with the **existing key**, for example
   `network/vpc/tofu.tfstate`, so it finds its state.
4. If you run OpenTofu, set the [engine](/guide/engines) to `opentofu`, in the version you use.
5. Run `terranova init` and `terranova plan` on the group. The plan must report no changes before
   you delete the unit.

Both tools can manage different parts of a repository during the transition, as long as each unit
has a single owner.

Checked against the Terragrunt 1.2 documentation. Spotted a mistake? Please
[open an issue](https://github.com/techcode-io/terranova/issues).
