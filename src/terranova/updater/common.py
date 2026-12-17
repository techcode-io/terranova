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
"""Pieces shared by every install method: versions, detection and file moves."""

import os
import platform
import re
import shutil
import sys
import time
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Final, NamedTuple

from terranova.exceptions import (
    SelfUpdateDownloadError,
    SelfUpdateError,
    SelfUpdateInstallError,
    SelfUpdatePermissionError,
    UnsupportedInstallMethodError,
)

RELEASES_URL: Final[str] = "https://github.com/techcode-io/terranova/releases"
LATEST_URL: Final[str] = f"{RELEASES_URL}/latest"
CHECKSUMS_NAME: Final[str] = "SHA256SUMS"
LATEST_VERSION: Final[str] = "latest"
PACKAGE_PREFIX: Final[Path] = Path("/opt/terranova")
OLD_BUNDLE_MARKER: Final[str] = ".terranova-old-"
"""Prefix of a replaced bundle left behind, removed by `cleanup_previous_update`."""
UPDATE_STAGING_MARKER: Final[str] = ".terranova-update-"
"""Prefix of the directory a new bundle is extracted to before it is swapped in."""
LEFTOVER_MIN_AGE_SECONDS: Final[int] = 60 * 60
"""Leftovers younger than this may belong to an update still running: keep them."""

_VERSION: Final[re.Pattern[str]] = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-(\S+))?$")
_OS_NAMES: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"Linux": "linux", "Darwin": "darwin", "Windows": "windows"}
)
_ARCH_NAMES: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
)


class InstallMethod(StrEnum):
    """How the running bundle was installed, which decides how to replace it."""

    TARBALL = "tarball"
    PACKAGE = "package"
    ZIP = "zip"


class Installation(NamedTuple):
    """The running bundle: its install method, directory and architecture."""

    method: InstallMethod
    bundle_dir: Path
    arch: str


def parse_version(version: str) -> str:
    """
    Normalize a user-given version (`v1.2.3` -> `1.2.3`).

    Raises:
        ValueError: if it isn't `x.y.z`, optionally with a pre-release suffix.
    """
    version = version.strip().removeprefix("v")
    if not _VERSION.match(version):
        raise ValueError(f"`{version}` isn't a valid version (expected `x.y.z`)")
    return version


def version_key(version: str) -> tuple[int, int, int, int]:
    """Sort key where a pre-release (`0.11.0-dev`) sorts before its release."""
    match = _VERSION.match(version)
    if not match:
        return (0, 0, 0, 0)
    major, minor, patch, pre = match.groups()
    return (int(major), int(minor), int(patch), 0 if pre else 1)


def is_newer(candidate: str, current: str) -> bool:
    """Whether `candidate` is a strictly newer version than `current`."""
    return version_key(candidate) > version_key(current)


def _is_frozen() -> bool:
    """Whether this process runs from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def _bundle_dir() -> Path:
    """Directory of the running bundle, following the `bin-dir` symlink to it."""
    return Path(sys.executable).resolve().parent


def detect_installation() -> Installation:
    """
    Find how the running terranova was installed.

    Raises:
        UnsupportedInstallMethodError: if it isn't a release bundle this command
            knows how to replace.
    """
    if not _is_frozen():
        raise UnsupportedInstallMethodError(
            "it isn't a standalone release bundle (installed with pip/uv, or run from source)"
        )
    system, machine = platform.system(), platform.machine().lower()
    os_name, arch = _OS_NAMES.get(system), _ARCH_NAMES.get(machine)
    if os_name is None or arch is None:
        raise UnsupportedInstallMethodError(
            f"no release is published for `{system}/{machine}`"
        )
    bundle_dir = _bundle_dir()
    match os_name:
        case "darwin":
            return Installation(InstallMethod.TARBALL, bundle_dir, arch)
        case "windows":
            return Installation(InstallMethod.ZIP, bundle_dir, arch)
        case _:
            if bundle_dir != PACKAGE_PREFIX:
                raise UnsupportedInstallMethodError(
                    f"`{bundle_dir.as_posix()}` isn't the `{PACKAGE_PREFIX.as_posix()}` "
                    + "directory the deb/rpm packages install to",
                    "Install terranova with the install script, which uses the deb/rpm packages.",
                )
            return Installation(InstallMethod.PACKAGE, bundle_dir, arch)


def ensure_writable(*paths: Path) -> None:
    """Fail early, with an explanation, instead of on a half-done swap."""
    for path in paths:
        if not os.access(path, os.W_OK):
            raise SelfUpdatePermissionError(path)


def move_tree(src: Path, dst: Path) -> None:
    """
    Move `src` to `dst` file by file.

    Windows refuses to rename a directory holding the running executable or a
    loaded DLL, but does allow renaming those files themselves.
    """
    if src.is_dir() and not src.is_symlink():
        dst.mkdir(parents=True, exist_ok=True)
        for child in src.iterdir():
            move_tree(child, dst / child.name)
        src.rmdir()
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)


def cleanup_previous_update() -> None:
    """Best-effort removal of a bundle replaced by an earlier `self update`."""
    if not _is_frozen():
        return
    bundle_dir = _bundle_dir()
    for parent in (bundle_dir, bundle_dir.parent):
        try:
            leftovers = [
                p for p in parent.iterdir() if p.name.startswith(OLD_BUNDLE_MARKER)
            ]
        except OSError:
            continue
        for leftover in leftovers:
            try:
                age = time.time() - leftover.stat().st_mtime
            except OSError:
                continue
            if age >= LEFTOVER_MIN_AGE_SECONDS:
                shutil.rmtree(leftover, ignore_errors=True)


def denied_path(err: PermissionError, default: Path) -> Path:
    """Path a `PermissionError` was raised for, or `default` when it names none."""
    filename: object = err.filename  # pyright: ignore[reportAny]
    return Path(filename) if isinstance(filename, str) else default


def invalid_archive(version: str, err: Exception | str) -> SelfUpdateDownloadError:
    """Explain a release archive that can't be extracted."""
    return SelfUpdateDownloadError(version, f"invalid archive: {err}")


def swap_error(err: OSError, bundle_dir: Path, version: str) -> SelfUpdateError:
    """Explain a filesystem error raised while replacing `bundle_dir`."""
    if isinstance(err, PermissionError):
        return SelfUpdatePermissionError(denied_path(err, bundle_dir))
    return SelfUpdateInstallError(version, str(err))
