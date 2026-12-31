---
description: Turn existing Terraform root modules into terranova resource groups without touching their state.
---

# Coming from plain Terraform

A resource group *is* a Terraform root module. Adopting terranova means adding manifests, one root
module at a time, without changing resources or state.

## Adopt a first root module

1. Move it below `conf/resources`, or [point `--conf-dir`](/guide/resource-groups#lay-out-the-configuration)
   at a directory with that layout. With a local state, move `terraform.tfstate` along.
2. Add a manifest:

   ```yaml
   # conf/resources/network/manifest.yml
   version: "1.4"

   metadata:
     name: Network
     description: The network every application runs in.
   ```

3. If it contains symbolic links, move the files they point to into `conf/shared` and declare the links
   under [`dependencies`](/guide/shared-dependencies), or replace them with copies. `terranova init`
   **removes every undeclared link** at the top level of the group, a linked `backend.tf` included.
4. Keep its backend block as it is, **including the key**. A setting in the group's own files takes
   precedence over the one terranova would derive, so the state stays in place.
5. Check that nothing changes:

   ```bash
   terranova init network
   terranova plan network
   ```

The plan must report no changes. If it wants to create everything, the group is looking at an empty
state: check the backend block before going further.

## Then use what you need

| You have | You can switch to |
|---|---|
| Provider blocks copied in every root module | [Shared dependencies](/guide/shared-dependencies) |
| `terraform_remote_state`, or outputs passed by scripts | [Imports](/guide/imports) |
| A script looping over directories | `terranova plan`, [in parallel](/guide/plan-and-apply#run-groups-in-parallel) |
| Path filters in CI | [`--auto-scope`](/guide/auto-scope) |
| `tfenv`, or a version agreed on by convention | [Pinned engines](/guide/engines) |
| Scripts in a wiki or a `scripts` directory | [Runbooks](/guide/runbooks) |

## Move to derived state keys

This is optional. To drop the hand-written keys, link a [shared backend](/guide/state#share-a-backend)
without a key, remove the backend block of the group, then:

```bash
terranova init network --migrate-state
```

Terraform asks before copying the state to the derived location. Check the plan again afterwards.

## Good to know

- Modules, workspaces, `*.tfvars` files and `.terraform.lock.hcl` keep working as before.
- Only [some environment variables](/guide/plan-and-apply#credentials-and-environment-variables)
  reach the providers. This is the most common surprise: check it first if authentication fails.
- `terranova docs`, `get` and `validate` need [annotations](/guide/generated-docs) on each resource.
  The other commands don't.
- To stop using terranova, replace the links with copies of the files and write the state keys in the
  backend blocks: what remains is plain Terraform.
