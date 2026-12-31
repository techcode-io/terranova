---
description: Plan, apply and destroy many Terraform root modules in dependency order, one after another or in parallel.
---

# Planning and applying

## The usual cycle

```bash
terranova init production/app
terranova plan production/app
terranova apply production/app
```

Leave the path out to run on every group. Plans are summarized per group; add `-v`, before the
command, for Terraform's debug logs.

## Order between groups

`plan` and `apply` read the [`imports`](./imports) of the manifests and sort the groups into
**waves**: the groups of a wave only depend on earlier waves. A cycle is rejected before anything
runs.

`destroy` runs in the reverse order, one group at a time, so that the outputs a group imports still
exist when it is destroyed. If you destroy groups one by one, start with those that import from others.

::: warning Up to version 0.11.0
`destroy` doesn't follow any order: destroy the groups one by one.
:::

## Run groups in parallel

```bash
terranova plan --strategy parallel
terranova apply --strategy parallel --auto-approve
```

- The groups of a wave run at the same time, and the next wave starts once all are done.
- `--group-concurrency 4` limits how many groups run at once. It defaults to the number of CPU
  cores. `--parallelism`, on `plan`, is Terraform's own limit inside a single group.
- `apply` needs `--auto-approve` or a saved plan, since several runs can't share one prompt.
- `fmt` and `validate` accept `--strategy parallel` too. They ignore the order, as they don't read
  imports.

## Keep going after a failure

By default a failure stops the run. With `--fail-at-end`, every other group still runs, and the
command fails at the end.

This includes the groups importing from the failed one: they run with the outputs of its last
successful apply. Prefer the default when applying changes that depend on each other.

## Apply exactly what was planned

```bash
terranova plan --out changes.tnplan
terranova apply changes.tnplan
```

The `.tnplan` file holds the plan of every group in the run, and `apply` takes its targets from it.

::: warning
Terraform plans can contain sensitive values in clear text, and so can a `.tnplan` file. Store it
like a secret, and don't commit it.
:::

## Credentials and environment variables

Terranova passes Terraform a filtered environment. Only these variables get through:

| Variables | Used for |
|---|---|
| `TF_*` | Terraform settings and input variables (`TF_VAR_name`) |
| `AWS_*` | AWS credentials |
| `ARM_*` | Azure credentials |
| `GITHUB_TOKEN`, `GITHUB_OWNER`, `GITHUB_BASE_URL` | GitHub credentials and target |
| `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_GHA_CREDS_PATH`, `GCLOUD_PROJECT`, `GCP_PROJECT`, `CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE`, `CLOUDSDK_CORE_PROJECT`, `CLOUDSDK_PROJECT` | Google Cloud credentials and project |
| `HOME`, `PATH`, `ASDF_*`, `TERRANOVA_*` | Finding tools and configuration |

Any other variable is **not** visible to providers, unless you list it in `TERRANOVA_PASS_ENV`. It
takes names and patterns, separated by commas:

```bash
export TERRANOVA_PASS_ENV="CLOUDFLARE_API_TOKEN,VAULT_*"
```

::: warning Up to version 0.11.0
`TERRANOVA_PASS_ENV`, `ARM_*` and `GITHUB_*` aren't supported. Declare an input variable, use it in the
provider block, and set it with `TF_VAR_name`.
:::

## Other Terraform commands

| Command | What it does |
|---|---|
| `terranova import <path> <address> <id>` | Bring an existing resource into the state |
| `terranova output <path> <name>` | Print an output |
| `terranova taint <path> <address>`, `untaint` | Force, or cancel, the replacement of a resource |
| `terranova validate [path]`, `fmt [path]` | Check and format the configuration. `validate` also requires [annotations](./generated-docs) |
| `terranova graph <path>` | Print the dependency graph of a group, for Graphviz |

The [CLI reference](/reference/cli) has every option. For anything else, run Terraform in the
directory of the group: it is an ordinary root module.
