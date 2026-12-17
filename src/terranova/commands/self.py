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
"""`terranova self ...`: manage the terranova installation itself."""

import click

from terranova import __version__
from terranova.exceptions import SelfUpdateError
from terranova.updater import (
    LATEST_VERSION,
    Updater,
    detect_installation,
    is_newer,
    parse_version,
)
from terranova.utils import log


def _version_option(
    _ctx: click.Context, param: click.Parameter, value: str | None
) -> str | None:
    """Normalize `--version` (`v1.2.3` -> `1.2.3`), rejecting anything but `x.y.z`."""
    if value is None or value == LATEST_VERSION:
        return None
    try:
        return parse_version(value)
    except ValueError as err:
        raise click.BadParameter(str(err), param=param) from err


@click.group("self")
def self_group() -> None:
    """Manage the terranova installation itself."""


@self_group.command("update")
@click.option(
    "--version",
    "version",
    default=None,
    callback=_version_option,
    help="Version to install, e.g. `0.11.0`. Defaults to the latest release.",
)
@click.option(
    "--check",
    is_flag=True,
    help="Only report whether an update is available: exit code 1 if so, 0 otherwise.",
)
@click.option(
    "-y", "--yes", is_flag=True, help="Update without asking for confirmation."
)
def self_update(version: str | None, check: bool, yes: bool) -> None:
    """Upgrade terranova in place to the latest release, or to `--version`."""
    updater = Updater()
    try:
        # Fail before any download when this installation can't be replaced.
        installation = None if check else detect_installation()
        if version is None:
            log.action("Resolve latest terranova version")
            target = updater.latest_version()
            available = is_newer(target, __version__)
        else:
            target = version
            available = target != __version__
    except SelfUpdateError as err:
        log.fatal("update terranova", err)

    if not available:
        log.action(f"terranova {__version__} is already up to date")
        return
    if check:
        log.action(f"terranova {target} is available (current: {__version__})")
        raise click.exceptions.Exit(1)

    assert installation is not None
    if not yes:
        click.confirm(
            f"Update terranova {__version__} to {target} "
            + f"in `{installation.bundle_dir}` ({installation.method})?",
            abort=True,
        )
    log.action(f"Update terranova {__version__} to {target}")
    try:
        updater.update(installation, target, downgrade=is_newer(__version__, target))
    except SelfUpdateError as err:
        log.fatal(f"update terranova to {target}", err)
    log.success(f"update terranova to {target}")
