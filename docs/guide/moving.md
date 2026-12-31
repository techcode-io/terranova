---
description: Rename or move a Terraform root module along with its remote state, with a plan check before and after.
---

# Moving a resource group

The [state location](./state) of a group follows its path. Renaming the directory by hand would
point it at an empty state, and the next plan would create everything again. `terranova mv` moves
the files and the state together:

```bash
terranova mv network platform/network --dry-run
terranova mv network platform/network
```

Both paths are relative to `conf/resources`.

## What happens

1. **Check.** The group must be initialized and its plan must report no changes. The destination
   must be free, both on disk and in the backend, and no relative path may break. Nothing is
   modified until all of this passes.
2. **Move the files**, with `git mv` when they are tracked, and update the `imports` of the groups
   that import from it.
3. **Try the new location.** A plan there must still report no changes. Otherwise everything is put
   back.
4. **Copy the state** with `init -migrate-state`, in every workspace.
5. **Check again** that the plan reports no changes.

If a step fails after the state started moving, the commands to restore the previous layout are
printed. When the location isn't derived from the path (your own backend key, a `cloud` workspace,
a local state), there is nothing to copy and steps 4 and 5 are skipped.

## Do it safely in a team

- Move a group in a dedicated pull request, and pause applies on it until the pull request is
  merged. A pipeline still using the old path would write to the old location.
- The old state is kept in the backend. Delete it once you are satisfied with the move.
- Use `--yes` to answer every prompt in non-interactive use.

## What isn't checked

- **Scripts run by runbooks**: only the manifest is checked. Update any `../` path they use.
- **`terraform_remote_state` data sources** reading the old location: update them by hand.
- **Paths computed by Terraform**, with `join()` for example, in *other* groups: references to the
  moved files are searched as text. This also means that one in a comment stops the move.
- **Unreadable manifests** are skipped with a warning: update their imports yourself.

If the state isn't where `init` would place it, because the directory was already renamed by hand,
the move is refused. Run `terranova init <source> --migrate-state` first.
