---
description: Upgrade the Terraform version one root module at a time instead of the whole repository at once.
---

# Upgrade Terraform one root module at a time

When a repository relies on the installed Terraform, a new version hits every root module on the
same day. Pin the version in each manifest and move them one by one.

## Freeze the current version

If your manifests have no `engine` block yet, add one to all of them:

```bash
terranova migrate
```

It asks which engine and version to add. Give the exact version you use today, `1.9.5` for example,
then check that nothing changes with `terranova plan`.

## Upgrade a first group

Pick one with little impact:

```yaml
# conf/resources/sandbox/manifest.yml
engine:
  name: terraform
  version: "1.10.5"
```

```bash
terranova init sandbox --upgrade
terranova plan sandbox
```

The version is downloaded on first use. If the plan reports no changes, apply it and move on to the
next group.

## Follow the progress

```bash
terranova runtime ls            # versions cached, and still pinned by a manifest
terranova runtime prune         # drop the ones nothing uses
```

## Good to know

- Once a newer Terraform wrote a state, an older one may refuse to read it. Read the
  [upgrade guides](https://developer.hashicorp.com/terraform/language/upgrade-guides) before
  applying, and back up the state.
- [Imports](/guide/imports) read each output with the engine of the group that owns it, so groups on
  different versions work together.

See also: [Terraform and OpenTofu versions](/guide/engines), [Try OpenTofu](./try-opentofu).
