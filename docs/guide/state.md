---
description: How terranova gives every Terraform root module its own state key in a shared S3, GCS, Azure or other backend.
---

# State location

Groups usually share one backend. Each still needs its own state in it, or they would overwrite
each other. Terranova derives that location from the path of the group.

## Share a backend

Leave the key out of the shared block:

```hcl
# conf/shared/backend.tf
terraform {
  backend "s3" {
    bucket = "example-terraform-states"
    region = "eu-west-1"
  }
}
```

Once [linked](./shared-dependencies) into `conf/resources/network/vpc`, `terranova init` detects
the backend and passes `-backend-config="key=network/vpc"`.

## What is derived

For a group at `network/vpc`:

| Backend | Derived setting |
|---|---|
| `s3`, `azurerm`, `cos`, `oss` | `key=network/vpc` |
| `gcs` | `prefix=network/vpc` |
| `consul` | `path=network/vpc` |
| `pg` | `schema_name=network_vpc_<hash>` |
| `kubernetes` | `secret_suffix=network-vpc-<hash>` |
| none, `local` | Nothing: the state lives in the directory of the group. A warning if a shared block sets a `path`. |
| `cloud`, `remote` | Nothing: the `workspaces` block or `TF_WORKSPACE` selects the workspace. A warning if a shared block pins a single workspace `name`. |
| `http` | Nothing: set a distinct `address` per group. A warning if it is missing or comes from a shared block. |
| Others | Nothing, and a warning: set a distinct location per group yourself. |

When a path isn't a valid name for the backend, it is adjusted and gets a short hash, so two
groups never share a location.

## Choose the location yourself

A setting in the group's **own** backend block wins over the derived one. That is how you adopt
existing code without moving its state:

```hcl
# conf/resources/network/vpc/backend.tf
terraform {
  backend "s3" {
    bucket = "example-terraform-states"
    region = "eu-west-1"
    key    = "legacy/vpc.tfstate"
  }
}
```

The same setting in a *shared* block doesn't win, since every group would get it. If several groups
initialized together end up at the same location, a warning names them.

## Good to know

- Files are read as Terraform reads them: hidden files are ignored and override files
  (`override.tf`, `*_override.tf`) replace the original backend. For groups pinned to OpenTofu,
  `.tofu` files are read too and hide the `.tf` file of the same name.
- If a file declaring a backend can't be parsed, `init` fails for that group rather than guessing.
- With `terranova init --no-backend`, nothing is derived.
- Because the location follows the path, renaming a directory by hand points it at a new, empty
  state. Use [`terranova mv`](./moving) instead.
