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
"""Windows: move the bundle's files aside and extract the release zip in their place."""

import io
import shutil
import tempfile
import zipfile
from pathlib import Path

from terranova.updater.common import (
    OLD_BUNDLE_MARKER,
    UPDATE_STAGING_MARKER,
    invalid_archive,
    move_tree,
    swap_error,
)


def asset_name(version: str, arch: str) -> str:
    """Name of the release zip for `version`/`arch`."""
    return f"terranova-{version}-windows-{arch}.zip"


def install(archive: bytes, bundle_dir: Path, version: str) -> None:
    """
    Extract the zip inside `bundle_dir`, move the current files aside, then move the new ones in.

    The running `.exe` can't be overwritten or deleted on Windows, only renamed,
    so the old files are left in an `OLD_BUNDLE_MARKER` directory that
    `cleanup_previous_update` removes on a later run.
    """
    staging: Path | None = None
    old: Path | None = None
    moved_out: list[Path] = []
    moved_in: list[Path] = []
    try:
        staging = Path(tempfile.mkdtemp(prefix=UPDATE_STAGING_MARKER, dir=bundle_dir))
        old = Path(tempfile.mkdtemp(prefix=OLD_BUNDLE_MARKER, dir=bundle_dir))
        current = [
            p
            for p in bundle_dir.iterdir()
            if not p.name.startswith((OLD_BUNDLE_MARKER, UPDATE_STAGING_MARKER))
        ]
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                zf.extractall(staging)
        except (zipfile.BadZipFile, OSError) as err:
            raise invalid_archive(version, err) from err
        if not (staging / "terranova.exe").is_file():
            raise invalid_archive(version, "no `terranova.exe` executable")

        try:
            # Tracked before moving, so a partially moved entry is rolled back too.
            for path in current:
                moved_out.append(path)
                move_tree(path, old / path.name)
            for path in list(staging.iterdir()):
                moved_in.append(bundle_dir / path.name)
                move_tree(path, bundle_dir / path.name)
        except OSError:
            # Put the previous files back, so the install stays usable.
            for path in moved_in:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
            for path in moved_out:
                if (old / path.name).exists():
                    move_tree(old / path.name, path)
            raise
    except OSError as err:
        raise swap_error(err, bundle_dir, version) from err
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        if old is not None:
            # Fails on the running `.exe`, which stays until the next run.
            shutil.rmtree(old, ignore_errors=True)
