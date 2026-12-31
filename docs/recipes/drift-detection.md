---
description: Detect Terraform drift across every root module with a scheduled job and detailed exit codes.
---

# Detect Terraform drift on a schedule

Someone fixes an incident from the cloud console, and the code no longer describes reality. A
nightly plan of every root module tells you before the next apply reverts the fix.

## Check once

```bash
terranova plan --detailed-exitcode --fail-at-end --strategy parallel --no-input
```

| Exit code | Meaning |
|---|---|
| 0 | No drift |
| 1 | At least one plan failed |
| 2 | Every plan succeeded, and at least one has changes |

::: warning Keep `--fail-at-end`
With `--detailed-exitcode`, a group with changes counts as a failure. Without `--fail-at-end`, the
run stops there and you only see the first group that drifted.
:::

## Check every night

```yaml
name: Drift

on:
  schedule:
    - cron: "0 5 * * *"
  workflow_dispatch:

permissions:
  contents: read

jobs:
  drift:
    runs-on: ubuntu-latest
    env:
      AWS_ACCESS_KEY_ID: ${{ secrets.AWS_ACCESS_KEY_ID }}
      AWS_SECRET_ACCESS_KEY: ${{ secrets.AWS_SECRET_ACCESS_KEY }}
    steps:
      - uses: actions/checkout@v7
      - run: curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh -s -- --version 0.11.0
      - run: terranova init
      - run: terranova plan --detailed-exitcode --fail-at-end --strategy parallel --no-input
```

The job fails on drift, so the usual GitHub notification is your alert. The log lists the resources
that differ, group by group.

## Good to know

- Changes merged but not applied yet show up as drift too.
- Lower `--group-concurrency` if your cloud provider limits the rate of API calls.

See also: [Planning and applying](/guide/plan-and-apply), [Plan only what a pull request changes](./pull-request-plans).
