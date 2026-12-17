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
"""
Replace the running terranova bundle with another release, in place.

Each install method has its own module: `tarball` (macOS), `zipball` (Windows) and
`package` (Linux deb/rpm); `common` holds what they share.
"""

import hashlib

import urllib3

from terranova.engines import find_checksum, new_http_client
from terranova.exceptions import SelfUpdateChecksumError, SelfUpdateDownloadError
from terranova.updater import package, tarball, zipball
from terranova.updater.common import (
    CHECKSUMS_NAME,
    LATEST_URL,
    LATEST_VERSION,
    LEFTOVER_MIN_AGE_SECONDS,
    OLD_BUNDLE_MARKER,
    RELEASES_URL,
    Installation,
    InstallMethod,
    cleanup_previous_update,
    detect_installation,
    ensure_writable,
    is_newer,
    parse_version,
)
from terranova.updater.package import Packager, detect_packager
from terranova.utils import log

__all__ = [
    "CHECKSUMS_NAME",
    "LATEST_URL",
    "LATEST_VERSION",
    "LEFTOVER_MIN_AGE_SECONDS",
    "OLD_BUNDLE_MARKER",
    "RELEASES_URL",
    "InstallMethod",
    "Installation",
    "Packager",
    "Updater",
    "cleanup_previous_update",
    "detect_installation",
    "detect_packager",
    "is_newer",
    "parse_version",
]


class Updater:
    """Looks up terranova releases and swaps the running bundle for one of them."""

    def __init__(self) -> None:
        """Init self updater."""
        self.__http = new_http_client()

    def latest_version(self) -> str:
        """
        Latest published release, from the redirect of `releases/latest`.

        Unlike GitHub's REST API, the redirect isn't rate-limited.

        Raises:
            SelfUpdateDownloadError: if the lookup fails.
        """
        try:
            response = self.__http.request("GET", LATEST_URL, redirect=False)
        except urllib3.exceptions.HTTPError as err:
            raise SelfUpdateDownloadError(LATEST_VERSION, str(err)) from err
        location = (
            response.headers.get("Location")
            if response.status in (301, 302, 303, 307, 308)
            else None
        )
        if not location:
            raise SelfUpdateDownloadError(
                LATEST_VERSION, f"HTTP {response.status} for {LATEST_URL}"
            )
        try:
            return parse_version(location.rstrip("/").rsplit("/", 1)[-1])
        except ValueError as err:
            raise SelfUpdateDownloadError(
                LATEST_VERSION, f"unexpected redirect to `{location}`"
            ) from err

    def update(
        self, installation: Installation, version: str, *, downgrade: bool = False
    ) -> None:
        """
        Replace the running bundle with release `version`.

        `downgrade` tells the package manager `version` is older than the installed one.

        Raises:
            SelfUpdateError: if the download, verification or install fails; the
                current install is left as it was.
        """
        bundle_dir, arch = installation.bundle_dir, installation.arch
        match installation.method:
            case InstallMethod.TARBALL:
                ensure_writable(bundle_dir, bundle_dir.parent)
                archive = self.download(tarball.asset_name(version, arch), version)
                tarball.install(archive, bundle_dir, version)
            case InstallMethod.ZIP:
                ensure_writable(bundle_dir)
                archive = self.download(zipball.asset_name(version, arch), version)
                zipball.install(archive, bundle_dir, version)
            case InstallMethod.PACKAGE:
                packager = package.detect_packager()
                name = package.asset_name(version, arch, packager.kind)
                data = self.download(name, version)
                package.install(packager, data, name, version, downgrade)

    def download(self, name: str, version: str) -> bytes:
        """
        Download release asset `name` and check it against the release's `SHA256SUMS`.

        Raises:
            SelfUpdateDownloadError: if a download fails or no checksum is published.
            SelfUpdateChecksumError: if the checksum doesn't match.
        """
        base_url = f"{RELEASES_URL}/download/{version}"
        log.action(f"Download {name}")
        asset = self.__fetch(f"{base_url}/{name}", version)
        sums = self.__fetch(f"{base_url}/{CHECKSUMS_NAME}", version)
        expected = find_checksum(sums, name)
        if expected is None:
            raise SelfUpdateDownloadError(
                version, f"no checksum published for `{name}`"
            )
        if hashlib.sha256(asset).hexdigest() != expected:
            raise SelfUpdateChecksumError(version, name)
        return asset

    def __fetch(self, url: str, version: str) -> bytes:
        """Download `url` in memory."""
        try:
            response = self.__http.request("GET", url)
        except urllib3.exceptions.HTTPError as err:
            raise SelfUpdateDownloadError(version, str(err)) from err
        if response.status != 200:
            raise SelfUpdateDownloadError(version, f"HTTP {response.status} for {url}")
        return response.data
