---
description: Practical recipes for Terraform and OpenTofu at scale with terranova, from pull request plans to drift detection.
---

# Recipes

Each recipe solves one common problem, from the files to write to the command to run.

| Problem | Recipe |
|---|---|
| CI plans the whole repository for a one-line change | [Plan only what a pull request changes](./pull-request-plans) |
| Someone changed the infrastructure outside Terraform | [Detect Terraform drift on a schedule](./drift-detection) |
| The same provider block is copied everywhere | [Share a Terraform provider without modules](./share-a-provider) |
| An apply succeeded, but does the service work? | [Run a smoke test after an apply](./smoke-test) |
| Upgrading Terraform everywhere at once is too risky | [Upgrade Terraform one root module at a time](./upgrade-terraform) |
| You want to evaluate OpenTofu without a big switch | [Try OpenTofu on one root module](./try-opentofu) |
