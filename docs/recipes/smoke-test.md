---
description: Run a script after terraform apply that reads the outputs of the state and checks that the service works.
---

# Run a smoke test after an apply

Terraform reports success once the API calls succeed, not once the service answers. You want a
check that uses the real outputs, versioned next to the resources.

## Write the check

```python
# conf/resources/app/runbooks/smoke_test.py
import os
import urllib.request

url = os.environ["app_url"]
with urllib.request.urlopen(url, timeout=10) as response:
    print(f"{url} answered {response.status}")
```

`urlopen` raises on an HTTP error, so the script fails when the service does.

## Declare it

```yaml
# conf/resources/app/manifest.yml
version: "1.4"

metadata:
  name: App
  description: The application servers.

imports:
  - from: app # The group itself
    import: app_url

runbooks:
  - name: smoke-test
    entrypoint: python3
    args: [smoke_test.py]
    env:
      - name: app_url
```

```hcl
# conf/resources/app/outputs.tf
output "app_url" {
  value = "https://app.example.com"
}
```

## Run it

```bash
terranova apply app && terranova runbook app smoke-test
```

The exit code is the one of the script, so a failing check fails a CI job.

## Good to know

- Runbooks never start by themselves: `apply` doesn't run them.
- A group importing from itself is only resolved by `terranova runbook`, from the state of the last
  apply. If it was never applied, the runbook fails with an explanation. Up to version 0.11.0,
  the script can receive a [warning instead of the value](/guide/imports#apply-the-source-first).
- Any tool works as an `entrypoint`: `ansible-playbook`, `kubectl`, your own binary.

See also: [Runbooks](/guide/runbooks).
