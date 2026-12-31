---
description: Share a Terraform provider, backend or any file between root modules without writing a module.
---

# Shared dependencies

Root modules often need the same provider, backend or version constraints. Keep one copy in
`conf/shared` and declare it in each group that uses it.

## Link a shared file

```yaml
# conf/resources/production/app/manifest.yml
dependencies:
  - source: providers/aws.tf # A file or directory, relative to conf/shared
    target: 00-aws.tf        # Where to link it, relative to the group
  - source: backend.tf
    target: 00-backend.tf
```

`terranova init` creates the links:

```
conf/resources/production/app
├── 00-aws.tf -> ../../../shared/providers/aws.tf
├── 00-backend.tf -> ../../../shared/backend.tf
├── main.tf
└── manifest.yml
```

- Terraform reads the linked file as part of the group, so anything valid in a `.tf` file works:
  providers, variables, locals, `*.auto.tfvars`, even resources.
- Prefixing targets, with `00-` for instance, keeps them apart from the files of the group.
- Missing parent directories of a target are created.

## Update the links

Links are recreated each time `init` runs, so run it after changing `dependencies`. Editing a
shared file needs no `init`, unless the change does in Terraform too (a new provider, for example).

::: warning
`init` removes every symbolic link at the top level of the group before creating the declared
ones. Declare a link in `dependencies` rather than creating it by hand.
:::

A regular file already present at the target is kept as is, and no link is created.

## Know what a shared change affects

A change to a shared file affects every group that links to it. `terranova plan --auto-scope`
[selects them](./auto-scope) for you.
