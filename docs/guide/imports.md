---
description: Pass outputs from one Terraform root module to another as input variables, without terraform_remote_state.
---

# Importing variables

A group can use the outputs of another one as input variables, without a
`terraform_remote_state` data source.

## Import an output

```yaml
# conf/resources/app/manifest.yml
imports:
  - from: network        # Path of the group, relative to conf/resources
    import: network_name # Output to read
    as: network          # Variable to set. Defaults to the name of the output
```

```hcl
# conf/resources/app/main.tf
variable "network" {
  type = string
}
```

- Terranova reads the output from the state of `network` and sets `TF_VAR_network`.
- `plan` and `apply` run `network` before `app`. See [the order between groups](./plan-and-apply#order-between-groups).
- The output must be a string, a number or a boolean. Encode anything else with `jsonencode()` and
  read it back with `jsondecode()`.

## Apply the source first

An import reads the **state** of the other group, not its plan. This has two consequences:

- Before its first plan, the group you import from must be initialized and applied. Check with
  `terranova output network network_name` if in doubt.
- When a change modifies an output, the plan of the importing groups still shows the old value
  until the source is applied. `terranova apply` without a saved plan isn't affected, since it
  reads each output right before running the group.

If the source has no outputs yet, the command stops and names the group to apply.

::: warning Up to version 0.11.0
Terranova doesn't stop, and a Terraform warning can end up as the value of the variable. Never apply
a plan containing "No outputs found".
:::

## Import from the group itself

A group can import its own outputs, for its [runbooks](./runbooks) only:

```yaml
# conf/resources/app/manifest.yml
imports:
  - from: app
    import: app_url
```

It is resolved when a runbook runs, from the state left by the last apply, and ignored by the
other commands. A cycle between two or more groups is still an error.
