---
description: How terranova lays out Terraform root modules as resource groups, and what goes into a manifest.
---

# Resource groups

A resource group is a directory with a `manifest.yml` and Terraform files: a root module, with
its own state.

## Lay out the configuration

By default terranova looks for a `conf` directory where you run it:

```
conf
├── resources
│   ├── dns
│   │   ├── main.tf
│   │   └── manifest.yml
│   └── production
│       ├── network
│       │   ├── main.tf
│       │   └── manifest.yml
│       └── app
│           ├── runbooks
│           │   └── smoke_test.py
│           ├── main.tf
│           └── manifest.yml
└── shared
    ├── providers
    │   └── aws.tf
    └── backend.tf
```

- `resources` holds the groups, at any depth. A group is named by its path: `production/app`.
- `shared` holds the files that groups [link to](./shared-dependencies).
- Use another directory with `--conf-dir`, before the command, or `TERRANOVA_CONF_DIR`:

```bash
terranova --conf-dir ./infra plan
```

## Write a manifest

Only `version` and `metadata` are required:

```yaml
version: "1.4"

metadata:
  name: Production network
  description: VPC, subnets and peering of the production account.
  url: https://github.com/example/infrastructure
  contact: mailto:platform@example.com
```

The [manifest reference](/reference/manifest) lists every field and the version that introduced it.

## Target one group, several or all

Commands that take an optional path treat it as a place to search from:

```bash
terranova plan production/app   # one group
terranova plan production       # every group below production
terranova plan                  # every group
```

Commands acting on one resource, output or runbook (`import`, `output`, `taint`, `untaint`,
`runbook`, `graph`) require the path of a group.

## Upgrade manifests

`terranova migrate` brings every manifest to the latest version in one run:

```bash
terranova migrate --dry-run
terranova migrate
```

- Comments, key order and quoting are preserved, and up-to-date manifests are skipped.
- Each manifest is validated before and after. An invalid one is reported and left untouched, the
  others are still migrated, and the command exits with code 1.
- Manifests older than 1.4 have no `engine` block: `migrate` asks once which
  [engine](./engines) to add to all of them. Without an interactive terminal it uses `terraform`
  and `system`, which keeps the current behavior.
