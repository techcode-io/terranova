---
layout: home
title: Terraform and OpenTofu at scale, without modules
titleTemplate: terranova

hero:
  name: terranova
  text: Terraform at scale, still plain Terraform
  tagline: Split your infrastructure into as many root modules as you need. Terranova shares configuration between them, passes outputs along, runs them in dependency order and plans only what changed. Works with Terraform and OpenTofu.
  actions:
    - theme: brand
      text: Get started
      link: /guide/getting-started
    - theme: alt
      text: Browse recipes
      link: /recipes/
    - theme: alt
      text: View on GitHub
      link: https://github.com/techcode-io/terranova
---

<div class="tn-section">

## The same job, twice

<p class="tn-lead">Three root modules share a provider and a backend. The database and the app both need an output of the network. Link the shared files, give each one its own state, then apply them in order.</p>

<div class="tn-compare">
<div class="tn-compare-side tn-compare-before">
<h3>With a script <span class="tn-count">order kept by hand</span></h3>

```bash
set -euo pipefail

for group in network database app; do
  dir=conf/resources/$group
  ln -sf ../../shared/aws.tf "$dir/00-aws.tf"
  ln -sf ../../shared/backend.tf "$dir/00-backend.tf"
  terraform -chdir="$dir" init \
    -backend-config="key=$group"
done

terraform -chdir=conf/resources/network \
  apply -auto-approve
TF_VAR_vpc_id=$(terraform \
  -chdir=conf/resources/network output -raw vpc_id)
export TF_VAR_vpc_id

pids=()
for group in database app; do
  terraform -chdir="conf/resources/$group" \
    apply -auto-approve &
  pids+=($!)
done
for pid in "${pids[@]}"; do wait "$pid"; done
```

</div>
<div class="tn-compare-side tn-compare-after">
<h3>With terranova <span class="tn-count">order read from the manifests</span></h3>

```yaml
# conf/resources/app/manifest.yml
version: "1.4"

metadata:
  name: App
  description: The application servers.

dependencies:
  - source: aws.tf
    target: 00-aws.tf
  - source: backend.tf
    target: 00-backend.tf

imports:
  - from: network
    import: vpc_id
```

```bash
terranova init
terranova apply --strategy parallel --auto-approve
```

</div>
</div>
</div>

<div class="tn-section">

## What it handles for you

<dl class="tn-capabilities">
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">🔗</span>Shared configuration without modules</dt>
    <dd>Declare a provider, a backend or any file once and link it wherever it is needed. <a href="./guide/shared-dependencies">Shared dependencies</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">📥</span>Outputs become inputs</dt>
    <dd>Import an output of another group as a variable; the run order follows. <a href="./guide/imports">Importing variables</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">🎯</span>Plan only what changed</dt>
    <dd>Map a git diff to the groups it affects, shared files and dependents included. <a href="./guide/auto-scope">Scoping to changes</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">⚡</span>Parallel, in the right order</dt>
    <dd>Run independent groups at the same time and wait for the ones they import from. <a href="./guide/plan-and-apply#run-groups-in-parallel">Run groups in parallel</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">🗄️</span>One state per group</dt>
    <dd>The state location is derived from the path of the group, for S3, GCS, Azure and more. <a href="./guide/state">State location</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">🚚</span>Reorganize without losing state</dt>
    <dd>Move a group, its state and the imports pointing at it, with a plan check before and after. <a href="./guide/moving">Moving a resource group</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">📌</span>Terraform or OpenTofu, pinned</dt>
    <dd>Choose the engine and its version per group; it is downloaded and verified for you. <a href="./guide/engines">Engine versions</a></dd>
  </div>
  <div class="tn-capability">
    <dt><span class="tn-emoji" aria-hidden="true">📚</span>Runbooks and documentation</dt>
    <dd>Keep operational scripts next to the resources, and generate docs from annotations. <a href="./guide/runbooks">Runbooks</a></dd>
  </div>
</dl>
</div>

<div class="tn-section tn-next">

## Already have Terraform code?

It stays as it is: a root module becomes a resource group by adding a `manifest.yml`. See [coming from plain Terraform](/migration/from-terraform) and [coming from Terragrunt](/migration/from-terragrunt).

</div>
