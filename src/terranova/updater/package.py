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
"""Linux: install the release deb/rpm with the system package manager."""

import os
import shutil
import tempfile
from pathlib import Path
from types import MappingProxyType
from typing import Final, NamedTuple

from proclet import Command, ErrorReturnCode

from terranova.exceptions import (
    SelfUpdateInstallError,
    SelfUpdatePermissionError,
    UnsupportedInstallMethodError,
)
from terranova.updater.common import PACKAGE_PREFIX
from terranova.utils import log

_RPM_ARCH_NAMES: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"amd64": "x86_64", "arm64": "aarch64"}
)


class Packager(NamedTuple):
    """Linux package format and the commands installing a package file given last."""

    kind: str
    command: tuple[str, ...]
    downgrade_command: tuple[str, ...]
    """Same as `command`, for a package older than the installed one."""

    def argv(self, package: Path, downgrade: bool = False) -> tuple[str, ...]:
        """Command line installing `package`."""
        command = self.downgrade_command if downgrade else self.command
        return (*command, package.as_posix())


def _which(name: str) -> bool:
    return shutil.which(name) is not None


def detect_packager() -> Packager:
    """
    Pick the package manager installing the deb/rpm, like `contrib/install.sh` does.

    Raises:
        UnsupportedInstallMethodError: if neither dpkg nor rpm is available.
        SelfUpdatePermissionError: if root is needed and `sudo` isn't available.
    """
    if _which("dpkg"):
        kind = "deb"
        if _which("apt-get"):
            command = ("apt-get", "install", "-y")
            downgrade = (*command, "--allow-downgrades")
        else:
            command = downgrade = ("dpkg", "-i")
    elif _which("rpm"):
        kind = "rpm"
        if _which("dnf"):
            command, downgrade = ("dnf", "install", "-y"), ("dnf", "downgrade", "-y")
        elif _which("zypper"):
            command = ("zypper", "--non-interactive", "--no-gpg-checks", "install")
            downgrade = (*command, "--oldpackage")
        elif _which("yum"):
            command, downgrade = ("yum", "install", "-y"), ("yum", "downgrade", "-y")
        else:
            command, downgrade = ("rpm", "-U"), ("rpm", "-U", "--oldpackage")
    else:
        raise UnsupportedInstallMethodError(
            "no supported package manager (dpkg or rpm) found"
        )
    if os.geteuid() != 0:
        if not _which("sudo"):
            raise SelfUpdatePermissionError(PACKAGE_PREFIX)
        command, downgrade = ("sudo", *command), ("sudo", *downgrade)
    return Packager(kind, command, downgrade)


def asset_name(version: str, arch: str, kind: str) -> str:
    """Name of the release package of `kind` (`deb` or `rpm`) for `version`/`arch`."""
    if kind == "rpm":
        return f"terranova-{version}-1.{_RPM_ARCH_NAMES[arch]}.rpm"
    return f"terranova_{version}_{arch}.deb"


def install(
    packager: Packager, data: bytes, name: str, version: str, downgrade: bool
) -> None:
    """
    Install the downloaded package `name` with `packager`.

    Raises:
        SelfUpdateInstallError: if the package manager fails.
    """
    with tempfile.TemporaryDirectory(prefix="terranova-update-") as tmp:
        package = Path(tmp) / name
        package.write_bytes(data)
        # Readable by the package manager when it runs as another user (`_apt`).
        Path(tmp).chmod(0o755)
        package.chmod(0o644)
        argv = packager.argv(package, downgrade)
        log.action(f"Run `{' '.join(argv)}`")
        try:
            Command(argv[0]).args(*argv[1:]).inherit().exec()
        except ErrorReturnCode as err:
            raise SelfUpdateInstallError(
                version, f"`{argv[0]}` exited with code {err.exit_code}"
            ) from err
