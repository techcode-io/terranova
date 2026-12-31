---
description: Reuse one Terraform provider and backend configuration across root modules, without a module or code generation.
---

# Share a Terraform provider without modules

Every root module needs its provider, its version constraint and its backend. Copies drift apart,
and a module can't help: a backend can't come from a module, and providers are best configured in
the root module.

## Keep one copy

```hcl
# conf/shared/aws.tf
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "team" {
  type = string
}

provider "aws" {
  region = "eu-west-1"

  default_tags {
    tags = { team = var.team }
  }
}
```

```hcl
# conf/shared/backend.tf
terraform {
  backend "s3" {
    bucket = "example-terraform-states"
    region = "eu-west-1"
  }
}
```

## Link it where it is needed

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
```

What differs between groups goes into a variable, set by each group:

```hcl
# conf/resources/app/terraform.tfvars
team = "web"
```

```bash
terranova init app
```

Terraform sees ordinary files, and the state key is [derived from the path](/guide/state) of the
group.

## Roll out a change

After editing `conf/shared/aws.tf`, plan every group that uses it:

```bash
terranova init --upgrade
terranova plan --auto-scope
```

## Good to know

- Ignore the links in git (`00-*.tf`) or commit them: `init` recreates them either way.
- To share *resources* used several times with different inputs, a module remains the right tool.

See also: [Shared dependencies](/guide/shared-dependencies).
