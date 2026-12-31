---
description: Keep operational scripts next to your Terraform resources and run them with the outputs they need.
---

# Runbooks

Some operations don't belong in Terraform: checking a service after a deployment, rotating a key,
bootstrapping a host. A runbook declares the tool to run next to the resources it is about.

## Declare a runbook

```yaml
# conf/resources/app/manifest.yml
imports:
  - from: app
    import: app_url

runbooks:
  - name: smoke-test
    entrypoint: python3
    args: [smoke_test.py]
    env:
      - name: app_url
```

```bash
terranova runbook app smoke-test
```

The tool runs in the `runbooks` directory of the group, or in a subdirectory of it with `workdir`.
The exit code of the tool becomes the one of the command.

## Pass environment variables

A runbook only sees the variables you list, plus a few set by terranova:

```yaml
env:
  - name: LOG_LEVEL      # Set a value
    value: debug
  - name: API_TOKEN      # Forward a variable, or fail if it isn't defined
  - name: HTTPS_PROXY    # Forward it only if it is defined
    if: is_defined
  - name: app_url        # Forward an imported output
```

- [Imports](./imports) take precedence over your environment.
- `TERRANOVA_PATH`, `TERRANOVA_CONF_DIR` and `TERRANOVA_RUNBOOK_NAME` are always set, and `PATH`
  is inherited.
- If the group pins an [engine](./engines), its binary comes first on the `PATH`.

## On Windows

Entrypoints run without a shell. Use an `.exe` or a `.cmd`, or name the interpreter, rather than
a `.sh` script.

See the recipe: [Smoke test after an apply](/recipes/smoke-test).
