---
description: Every field of the terranova manifest.yml, and the manifest version that introduced it.
outline: [2, 3]
---

# Manifest reference

A complete `manifest.yml`:

```yaml
version: "1.4"

metadata:
  name: App
  description: The application servers.
  url: https://github.com/example/infrastructure
  contact: mailto:web@example.com

engine:
  name: terraform
  version: "1.9.5"

dependencies:
  - source: providers/aws.tf
    target: 00-aws.tf

imports:
  - from: network
    import: network_name
    as: network

runbooks:
  - name: smoke-test
    entrypoint: python3
    workdir: checks
    args: [smoke_test.py]
    env:
      - name: LOG_LEVEL
        value: debug
      - name: HTTPS_PROXY
        if: is_defined
```

## Versions

| Version | Adds |
|---|---|
| `1.0` | `metadata`, `dependencies` |
| `1.1` | `runbooks` |
| `1.2` | `imports` |
| `1.3` | `if` on the environment variables of runbooks |
| `1.4` | `engine` |

Quote the version. [`terranova migrate`](/guide/resource-groups#upgrade-manifests) upgrades existing
manifests. Unknown fields are ignored, so check the spelling when a setting has no effect. Lists
can't be empty: remove the field instead.

## `metadata`

Required. Used by the [generated documentation](/guide/generated-docs).

| Field | Required | Description |
|---|---|---|
| `name` | yes | Title of the group |
| `description` | yes | What the group is for |
| `url` | no | Link to the source or a related page |
| `contact` | no | Who to reach, as a link |

## `engine`

Which binary runs the group. Without it, `terraform` from the `PATH`. See
[Terraform and OpenTofu versions](/guide/engines).

| Field | Required | Description |
|---|---|---|
| `name` | yes | `terraform` or `opentofu` |
| `version` | yes | An exact version such as `"1.9.5"`, `latest` or `system` |

## `dependencies`

Files to link into the group during `init`. See [Shared dependencies](/guide/shared-dependencies).

| Field | Required | Description |
|---|---|---|
| `source` | yes | File or directory, relative to `conf/shared` |
| `target` | yes | Where to link it, relative to the group |

## `imports`

Outputs of other groups to use as variables. See [Importing variables](/guide/imports).

| Field | Required | Description |
|---|---|---|
| `from` | yes | Path of the group, relative to `conf/resources` |
| `import` | yes | Name of the output |
| `as` | no | Name of the variable. Defaults to the name of the output |

## `runbooks`

Tools to run with `terranova runbook`. See [Runbooks](/guide/runbooks).

| Field | Required | Description |
|---|---|---|
| `name` | yes | Name used on the command line, unique in the group |
| `entrypoint` | yes | Program to run |
| `workdir` | no | Subdirectory of `runbooks` to run in |
| `args` | no | List of arguments |
| `env` | no | List of environment variables |

### `runbooks[].env`

| Field | Required | Description |
|---|---|---|
| `name` | yes | Name of the variable |
| `value` | no | Value to set. Without it, the variable is taken from the imports, then from your environment, and must be defined |
| `if` | no | `is_defined` skips the variable when it isn't defined, instead of failing |
