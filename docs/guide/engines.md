---
description: Pin a Terraform or OpenTofu version per root module, downloaded and verified automatically.
---

# Terraform and OpenTofu versions

By default terranova runs the `terraform` found on your `PATH`. Pin an engine to give everyone, CI
included, the same version.

## Pin a version

```yaml
# conf/resources/app/manifest.yml
version: "1.4"
engine:
  name: terraform # Or opentofu
  version: "1.9.5"
```

| Version | Meaning |
|---|---|
| `"1.9.5"` | This exact version, downloaded once |
| `latest` | The newest stable version, looked up at most once every 24 hours |
| `system` | The `terraform` or `tofu` binary on the `PATH` |

- Downloads come from the official releases, are verified against the published SHA-256 checksums
  and cached in `~/.terranova/engines`.
- They are available for Linux, macOS and Windows, on amd64 and arm64.
- Each group has its own engine, so you can [upgrade gradually](/recipes/upgrade-terraform) or
  [try OpenTofu on one group](/recipes/try-opentofu).

## Manage the cache

```bash
terranova runtime ls                                # what is cached, and still pinned
terranova runtime install 1.9.5                     # download ahead of time
terranova runtime install 1.8.5 --engine opentofu
terranova runtime rm 1.9.5                          # refuses if a manifest pins it
terranova runtime prune --dry-run                   # what no manifest pins anymore
```

`runtime install` doesn't need a `conf` directory, which makes it handy to prepare a CI image or a
machine without network access.
