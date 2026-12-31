---
description: Evaluate OpenTofu on a single root module while the rest of the repository stays on Terraform.
---

# Try OpenTofu on one root module

Moving a whole repository to OpenTofu is a big decision. Moving one root module is a small one, and
the others don't notice.

## Switch one group

```yaml
# conf/resources/sandbox/manifest.yml
version: "1.4"

metadata:
  name: Sandbox
  description: Where new tools are tried first.

engine:
  name: opentofu
  version: "1.8.5"
```

```bash
terranova init sandbox --upgrade
terranova plan sandbox
```

There is nothing to install: terranova downloads `tofu` and verifies its checksum. The commands
stay the same, and every other group keeps its own engine.

## Before you apply

- Back up the state of the group, and read the
  [OpenTofu migration guide](https://opentofu.org/docs/intro/migration/): the version to choose
  depends on the Terraform version you come from.
- The plan should report no changes. If it does, stop and find out why.
- `--upgrade` refreshes the dependency lock file, since OpenTofu uses its own provider registry.

## Good to know

- Groups can [import](/guide/imports) from each other across engines: each output is read with the
  engine of the group that owns it.
- To go back before applying, restore the manifest and the lock file, then run `init` again.

See also: [Terraform and OpenTofu versions](/guide/engines).
