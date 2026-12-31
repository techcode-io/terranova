---
description: Create two Terraform root modules with terranova, pass an output from one to the other and apply them in order. No cloud account needed.
---

# Getting started

In this tutorial you create two resource groups, pass an output from one to the other and
apply both in order. It only uses `terraform_data`, a resource built into Terraform, so you
need neither a cloud account nor credentials.

## Install

::: code-group

```bash [Linux and macOS]
curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh
```

```powershell [Windows]
irm https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.ps1 | iex
```

:::

You don't need to install Terraform: the manifests below pin a version, which terranova
downloads. [Installation](./installation) covers pinning, upgrades and shell completion.

## Create a resource group

A **resource group** is a Terraform root module with a `manifest.yml` next to its `.tf` files.
Groups live in `conf/resources`:

```bash
mkdir -p conf/resources/network conf/resources/app
```

::: code-group

```yaml [conf/resources/network/manifest.yml]
version: "1.4"

metadata:
  name: Network
  description: The network every application runs in.

engine:
  name: terraform
  version: "1.9.5"
```

```hcl [conf/resources/network/main.tf]
/*
@name Main network
@owner platform-team
*/
resource "terraform_data" "network" {
  input = "network-main"
}

output "network_name" {
  value = terraform_data.network.output
}
```

:::

The comment above the resource is an annotation: `terranova docs` and `terranova get` read it.

Initialize the group, then apply it:

```bash
terranova init network
terranova apply network
```

## Use its output in another group

The `app` group imports `network_name` as its `network` variable:

::: code-group

```yaml [conf/resources/app/manifest.yml]
version: "1.4"

metadata:
  name: App
  description: An application running in the main network.

engine:
  name: terraform
  version: "1.9.5"

imports:
  - from: network
    import: network_name
    as: network
```

```hcl [conf/resources/app/main.tf]
variable "network" {
  type = string
}

/*
@name Application
@owner web-team
*/
resource "terraform_data" "app" {
  input = "app in ${var.network}"
}
```

:::

Without a path, a command targets every group:

```bash
terranova init
terranova apply --auto-approve
```

```
▸ Applying plan: network
network: Plan: 0 to add, 0 to change, 0 to destroy.
▸ Applying plan: app
app: Plan: 1 to add, 0 to change, 0 to destroy.
  + terraform_data.app
```

`network` runs first because `app` imports from it: you never declare the order yourself.

## Look around

```bash
terranova get                              # every resource, in a table
terranova get --selector owner=web-team    # only the ones of a team
terranova output network network_name      # one output
```

## Next steps

- Link a provider or a backend into several groups: [Shared dependencies](./shared-dependencies).
- Keep each state in S3, GCS or Azure: [State location](./state).
- Plan only what a branch changes: [Scoping to changes](./auto-scope).
- Bring existing code: [Coming from plain Terraform](/migration/from-terraform).
