---
description: Run terraform plan only on the root modules affected by a git diff, including shared files and dependent modules.
---

# Scoping to changes

With `--auto-scope`, or `-A`, terranova works out from git which groups to target.

```bash
terranova plan --auto-scope
```

It is available on `plan`, `apply`, `destroy`, `docs` and `migrate`.

## What counts as a change

- **Without `--base`**: what you haven't committed yet, staged or not, plus untracked files that
  aren't ignored.
- **With `--base origin/main`**: everything since your branch left `origin/main`, commits included.
  This is what you want in CI. Uncommitted and untracked files still count.

A `.terraform.lock.hcl` that `terranova init` just created, or where only checksums differ, isn't a
change. Up to version 0.11.0 it is:
[commit the lock files](/recipes/pull-request-plans#commit-the-lock-files).

```bash
terranova plan --auto-scope --base origin/main
```

## Which groups are selected

| Changed file | Groups selected |
|---|---|
| In a group, at any depth | That group |
| In `conf/shared` | Every group whose `dependencies` link to it |
| Anywhere else | None |

## Include dependents

If `app` imports an output of `network`, changing `network` can change `app` too. Add
`--include-dependents` to select the groups importing from a selected one, directly or not:

```bash
terranova plan -A --base origin/main --include-dependents
```

It works with `plan` and `apply`, not with `destroy`, which never widens its scope by itself.

## Good to know

- It can't be combined with a path or a `.tnplan` file. To apply a scoped plan, save it:
  `terranova plan -A --out changes.tnplan`, then `terranova apply changes.tnplan`.
- The git history must be available: use `fetch-depth: 0` with `actions/checkout`.
- A deleted group isn't selected, as its manifest is gone. Run `terranova destroy` on it **before**
  deleting its directory.

See the recipe: [Plan only what a pull request changes](/recipes/pull-request-plans).
