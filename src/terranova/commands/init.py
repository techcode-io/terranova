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
import os
from pathlib import Path
from typing import Final

import click
from click.exceptions import Exit
from proclet import ErrorReturnCode

from terranova.backends import (
    StateLocation,
    StatePlacement,
    detect_backend,
    state_placement,
)
from terranova.commands.helpers import (
    complete_resource_path,
    mount_context,
    read_manifest,
    resource_dirs,
)
from terranova.exceptions import ExplainedError, InvalidResourcesError
from terranova.utils import IS_WINDOWS, AppContext, log

_WINDOWS_SYMLINK_HINT: Final[str] = (
    "On Windows, enable Developer Mode or run as administrator to allow creating symbolic links"
)


def _is_inside_group(group_dir: str, rel_dir: str) -> bool:
    """
    Whether `rel_dir`, relative to the group, really is in it (not linked).

    Args:
        group_dir: the group, as an absolute path (never relative to the
            current directory, which `init` changes to the group).
        rel_dir: the directory, relative to the group.
    """
    group = os.path.realpath(group_dir)
    directory = os.path.realpath(os.path.join(group_dir, rel_dir))
    return directory == group or directory.startswith(group + os.sep)


def _place_state(
    full_path: Path,
    rel_path: str,
    engine_name: str,
    placed: dict[StateLocation, str] | None,
) -> StatePlacement:
    """
    Give a resource group its own state in a shared backend, warning when it can't.

    Raises:
        InvalidResourcesError: if the backend can't be detected.
    """
    placement = state_placement(detect_backend(full_path, engine_name), rel_path)
    if placement.unplaced:
        log.warning(
            [
                f"Cannot derive a state location for {rel_path} with this backend",
                (
                    "Set a distinct one per resource group in its backend block, or "
                    "resource groups sharing this backend overwrite each other's state"
                ),
            ]
        )
    if placement.location and placed is not None:
        owner = placed.setdefault(placement.location, rel_path)
        if owner != rel_path:
            log.warning(
                [
                    f"The state of {rel_path} is at the same location as {owner}",
                    (
                        "Set a distinct one in its backend block, or remove it "
                        "to derive one, or they overwrite each other's state"
                    ),
                ]
            )
    return placement


def init_resource_group(
    ctx: AppContext,
    full_path: Path,
    *,
    migrate_state: bool = False,
    no_backend: bool = False,
    reconfigure: bool = False,
    upgrade: bool = False,
    force_copy: bool = False,
    placement: StatePlacement | None = None,
    placed: dict[StateLocation, str] | None = None,
) -> None:
    """
    Initialize one resource group: link its shared dependencies, then run terraform init.

    The state location is derived from the group's path relative to the resources
    directory, unless `placement` is given (`terranova mv` trying a new location with
    the state still at the old one). `placed` holds the group whose state is at each
    location so far, to warn about collisions.
    This function handles manifest and symlink errors by logging and exiting.

    Raises:
        ErrorReturnCode: if terraform init fails.
        InvalidResourcesError: if the backend can't be detected.
    """
    # Ensure manifest exists and can be read
    manifest = read_manifest(full_path)

    # Remove all symbolic links
    symbolic_links = [file for file in full_path.iterdir() if file.is_symlink()]
    for link in symbolic_links:
        os.unlink(link.as_posix())

    # Save workdir
    cwd = os.getcwd()
    group_dir = os.path.abspath(full_path)
    try:
        # Switch to resources dir
        os.chdir(full_path.as_posix())

        # Create new symbolic links, the first dependency winning a shared target
        seen_targets: set[str] = set()
        if manifest.dependencies:
            for dependency in manifest.dependencies:
                try:
                    # Ensure parent directories exist
                    target_dirname = os.path.dirname(dependency.target)
                    if target_dirname:
                        os.makedirs(target_dirname, exist_ok=True)

                    source = ctx.shared_dir.joinpath(dependency.source)
                    link = os.path.relpath(
                        source.as_posix(),
                        full_path.joinpath(target_dirname).as_posix(),
                    )

                    # A link in a subdirectory survives the cleanup above: replace
                    # it when outdated (e.g. dangling once the group moved, being
                    # relative), but never through a linked directory, whose
                    # content belongs to the shared dir.
                    target = os.path.normpath(dependency.target)
                    first = target not in seen_targets
                    seen_targets.add(target)
                    if (
                        first
                        and os.path.islink(dependency.target)
                        and os.readlink(dependency.target) != link
                        and _is_inside_group(group_dir, target_dirname)
                    ):
                        os.unlink(dependency.target)

                    os.symlink(
                        link,
                        dependency.target,
                        # Windows needs to know up front whether it links a directory
                        target_is_directory=source.is_dir(),
                    )
                except FileExistsError:
                    # A regular file is already there and it's probably fine
                    pass
                except OSError as err:
                    log.fatal(
                        f"create the symbolic link: {dependency.target}",
                        ExplainedError(
                            str(err),
                            _WINDOWS_SYMLINK_HINT if IS_WINDOWS else None,
                        ),
                    )
    finally:
        os.chdir(cwd)

    # Cleanup various directories
    for dirname in ["outputs", "templates", "runbooks"]:
        dir_path = full_path / dirname
        try:
            # Is it empty
            if dir_path.exists() and dir_path.is_dir() and not any(dir_path.iterdir()):
                dir_path.rmdir()
        except OSError:
            log.fatal(f"delete the directory at: {dir_path.as_posix()}")

    # Mount terraform context
    terraform = mount_context(
        full_path,
        ctx.resources_dir,
        ctx.terraform_shared_plugin_cache_dir,
        ctx.verbose,
        manifest=manifest,
    )
    # The backend isn't configured at all with `no_backend`
    if no_backend:
        placement = StatePlacement()
    elif placement is None:
        rel_path = Path(os.path.relpath(full_path, ctx.resources_dir)).as_posix()
        placement = _place_state(
            full_path,
            rel_path,
            manifest.engine.name if manifest.engine else "terraform",
            placed,
        )
    terraform.init(
        backend_config=placement.backend_config or None,
        migrate_state=migrate_state,
        no_backend=no_backend,
        reconfigure=reconfigure,
        upgrade=upgrade,
        force_copy=force_copy,
    )


@click.command("init")
@click.argument("path", type=str, required=False, shell_complete=complete_resource_path)
@click.option(
    "--migrate-state",
    help="Reconfigure a backend, and attempt to migrate any existing state.",
    is_flag=True,
)
@click.option(
    "--no-backend",
    help="Disable backend for this configuration and use what was previously instead.",
    is_flag=True,
)
@click.option(
    "--reconfigure",
    help="Reconfigure a backend, ignoring any saved configuration.",
    is_flag=True,
)
@click.option(
    "--upgrade", help="Install the latest module and provider versions.", is_flag=True
)
@click.option(
    "--fail-at-end",
    help="If specified, only fail afterwards; allow all non-impacted projects to continue.",
    default=False,
    is_flag=True,
)
@click.pass_obj
def init(
    ctx: AppContext,
    path: str | None,
    migrate_state: bool,
    no_backend: bool,
    reconfigure: bool,
    upgrade: bool,
    fail_at_end: bool,
) -> None:
    """Init resources manifest."""
    # Find all resources manifests
    paths = resource_dirs(ctx.resources_dir, path)

    # Store errors if fail_at_end
    errors = False

    # Resource group whose state is at each location, to warn about collisions
    placed: dict[StateLocation, str] = {}

    # Init all paths
    for full_path, rel_path in paths:
        log.action(f"Initializing: {rel_path}")
        try:
            init_resource_group(
                ctx,
                full_path,
                migrate_state=migrate_state,
                no_backend=no_backend,
                reconfigure=reconfigure,
                upgrade=upgrade,
                placed=placed,
            )
        except InvalidResourcesError as err:
            log.failure(f"detect the backend of {rel_path}", err)
            errors = True
            if not fail_at_end:
                break
        except ErrorReturnCode:
            errors = True
            if not fail_at_end:
                break

    # Report any errors if fail_at_end has been enabled
    if errors:
        raise Exit(code=1)
