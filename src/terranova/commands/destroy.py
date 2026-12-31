#
# Copyright 2023-2025 Elasticsearch B.V.
# Copyright 2026-present Adrien Mannocci
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
import click
from click.exceptions import Exit
from proclet import ErrorReturnCode

from terranova.commands.helpers import (
    auto_scope_option,
    base_option,
    complete_resource_path,
    mount_context,
    read_manifests_and_waves,
    resolve_resource_dirs,
)
from terranova.graph import normalize_rel_path
from terranova.utils import AppContext, log


@click.command("destroy")
@click.argument("path", type=str, required=False, shell_complete=complete_resource_path)
@auto_scope_option
@base_option
@click.pass_obj
def destroy(
    ctx: AppContext, path: str | None, auto_scope: bool, base: str | None
) -> None:
    """Destroy previously-created resources, importing groups first."""
    # Find all resources manifests
    paths = resolve_resource_dirs(
        ctx.conf_dir, ctx.resources_dir, path, auto_scope, base
    )

    # Reverse of the apply order: a group is destroyed while the outputs it imports
    # still exist
    manifests, waves = read_manifests_and_waves(paths)
    by_node = {normalize_rel_path(entry[1]): entry for entry in paths}
    ordered = [by_node[node] for wave in reversed(waves) for node in wave]

    for full_path, rel_path in ordered:
        log.action(f"Destroying resources: {rel_path}")

        # Mount terraform context
        terraform = mount_context(
            full_path,
            ctx.resources_dir,
            ctx.terraform_shared_plugin_cache_dir,
            ctx.verbose,
            manifest=manifests[rel_path],
            import_vars=True,
        )

        # Execute destroy command
        try:
            terraform.destroy()
        except ErrorReturnCode as err:
            raise Exit(code=err.exit_code) from err
