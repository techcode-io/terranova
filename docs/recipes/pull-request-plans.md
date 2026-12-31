---
description: A GitHub Actions workflow that runs terraform plan only on the root modules a pull request affects.
---

# Plan only what a pull request changes

With dozens of root modules, planning all of them for each pull request is slow and buries the
interesting plan. You want the ones the branch touches, plus those a shared file or an output
affects.

## Commit the lock files

Up to terranova 0.11.0, a `.terraform.lock.hcl` that `terranova init` creates or updates in the job
selects its group, even if the pull request never touched it. Later versions ignore it, but
committed lock files also keep providers identical everywhere. Before using these workflows:

- Commit the `.terraform.lock.hcl` of every group. If your team doesn't work on Linux, record the
  checksums for the runner too: `terraform providers lock -platform=linux_amd64 -platform=darwin_arm64`.
- Add `.terraform/` to `.gitignore`.

## With GitHub Actions

```yaml
name: Plan

on: pull_request

permissions:
  contents: read

jobs:
  plan:
    runs-on: ubuntu-latest
    env:
      AWS_ACCESS_KEY_ID: ${{ secrets.AWS_ACCESS_KEY_ID }}
      AWS_SECRET_ACCESS_KEY: ${{ secrets.AWS_SECRET_ACCESS_KEY }}
      TF_CLI_ARGS_init: -lockfile=readonly # Use the committed lock files
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0 # The history is needed to compare with the base branch

      - name: Install terranova
        run: curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh -s -- --version 0.11.0

      - name: Initialize
        run: terranova init

      - name: Plan
        run: |
          terranova plan --auto-scope --base "origin/$GITHUB_BASE_REF" \
            --include-dependents --strategy parallel --fail-at-end --no-input
```

- `--auto-scope --base` selects the groups changed since the branch left the base branch,
  including those [linked to a changed shared file](/guide/auto-scope#which-groups-are-selected).
- `--include-dependents` adds the groups importing from them.
- `terranova init` runs on every group, because reading an import requires the source group to be
  initialized too.
- `-lockfile=readonly` stops `init` from editing lock files. If one is missing or lacks a provider,
  the job fails instead of picking a version by itself.
- [Pin an engine](/guide/engines) in the manifests, or install Terraform in the job.

## Apply after the merge

On the main branch, compare with the commit before the push:

```yaml
name: Apply

on:
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: apply # One apply at a time
  queue: max # Keep every waiting run

jobs:
  apply:
    runs-on: ubuntu-latest
    env:
      AWS_ACCESS_KEY_ID: ${{ secrets.AWS_ACCESS_KEY_ID }}
      AWS_SECRET_ACCESS_KEY: ${{ secrets.AWS_SECRET_ACCESS_KEY }}
      TF_CLI_ARGS_init: -lockfile=readonly # Use the committed lock files
      BEFORE: ${{ github.event.before }}
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - run: curl -fsSL https://raw.githubusercontent.com/techcode-io/terranova/main/contrib/install.sh | sh -s -- --version 0.11.0
      - run: terranova init
      - run: terranova apply --auto-scope --base "$BEFORE" --include-dependents --auto-approve
```

## Good to know

- Only [some environment variables](/guide/plan-and-apply#credentials-and-environment-variables)
  reach the providers. List any other in `TERRANOVA_PASS_ENV`.
- Keep `queue: max`. By default, GitHub cancels a waiting run when a newer one arrives, and the
  changes of the cancelled run would never be applied. The queue holds up to 100 runs.
- If an apply job fails or is cancelled, the next push doesn't retry its groups, as they aren't in
  its diff. Run the job again.
- A deleted group isn't destroyed: run `terranova destroy` before removing its directory.
- Pull requests from forks don't receive secrets, so their plans can't reach your backend.

See also: [Scoping to changes](/guide/auto-scope), [Detect drift](./drift-detection).
