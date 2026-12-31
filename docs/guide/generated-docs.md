---
description: Generate Markdown documentation for Terraform resources from comments, and query resources by owner or any attribute.
---

# Generated documentation

Describe resources where they are defined, then generate a page per group or query them from the
command line.

## Annotate resources

Put a block comment right above a `resource` or `data` block, with one `@attribute value` per line:

```hcl
/*
@name Application
@owner web-team
@doc https://wiki.example.com/app
*/
resource "terraform_data" "app" {
  input = "app"
}
```

Attributes are free-form. `@name` is used as the title of the resource, and an attribute can be
repeated.

## Generate the pages

```bash
terranova docs --docs-dir ./infrastructure-docs
```

This writes one Markdown file per group, such as `infrastructure-docs/production/app.md`:

```markdown
# App

*An application running in the main network.*

## Resources

### Application

- owner: web-team
- doc: https://wiki.example.com/app
```

::: danger The target directory is replaced
Without a path or `--auto-scope`, `terranova docs` **deletes the docs directory** before writing to
it, so that pages of removed groups disappear. It defaults to `./docs`: if you keep other files
there, choose a dedicated directory with `--docs-dir`.
:::

## Query resources

```bash
terranova get                                  # all of them
terranova get production                       # below a path
terranova get --selector owner=web-team        # with an attribute value
terranova get --selector owner --selector doc  # with both attributes
```

## Good to know

- `docs`, `get` and `validate` fail on a `resource` without annotations, which makes `validate` a
  simple check that everything is documented. `data` blocks may go without.
- `init`, `plan`, `apply` and the other commands don't need annotations.
- Only the `.tf` files at the top level of the group are read, linked ones included.
