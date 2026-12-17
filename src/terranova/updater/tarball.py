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
"""macOS: swap the bundle directory for one extracted from the release tarball."""

import io
import os
import shutil
import tarfile
import tempfile
from pathlib import Path

from terranova.engines import EXECUTABLE_MODE
from terranova.updater.common import (
    OLD_BUNDLE_MARKER,
    UPDATE_STAGING_MARKER,
    invalid_archive,
    swap_error,
)


def asset_name(version: str, arch: str) -> str:
    """Name of the release tarball for `version`/`arch`."""
    return f"terranova-{version}-darwin-{arch}.tar.gz"


def install(archive: bytes, bundle_dir: Path, version: str) -> None:
    """
    Extract the tarball next to `bundle_dir`, then swap the two directories.

    The new bundle is complete before it replaces the old one, and the old one
    is put back if the swap fails, so a failure never leaves a partial install.
    """
    parent = bundle_dir.parent
    staging: Path | None = None
    old_root: Path | None = None
    try:
        staging = Path(tempfile.mkdtemp(prefix=UPDATE_STAGING_MARKER, dir=parent))
        old_root = Path(tempfile.mkdtemp(prefix=OLD_BUNDLE_MARKER, dir=parent))
        old = old_root / bundle_dir.name
        try:
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tf:
                tf.extractall(staging, filter="data")
        except (tarfile.TarError, OSError) as err:
            raise invalid_archive(version, err) from err
        executable = staging / "terranova"
        if not executable.is_file():
            raise invalid_archive(version, "no `terranova` executable")
        executable.chmod(EXECUTABLE_MODE)
        staging.chmod(bundle_dir.stat().st_mode & 0o7777)

        os.rename(bundle_dir, old)
        try:
            os.rename(staging, bundle_dir)
        except OSError:
            os.rename(old, bundle_dir)
            raise
    except OSError as err:
        raise swap_error(err, bundle_dir, version) from err
    finally:
        for path in (staging, old_root):
            if path is not None:
                shutil.rmtree(path, ignore_errors=True)
