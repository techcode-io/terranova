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
import hashlib
import io
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
import urllib3
from click.testing import CliRunner
from proclet import ErrorReturnCode

from terranova import updater
from terranova.cli import main
from terranova.exceptions import (
    SelfUpdateChecksumError,
    SelfUpdateDownloadError,
    SelfUpdateInstallError,
    SelfUpdatePermissionError,
    UnsupportedInstallMethodError,
)
from terranova.updater import (
    Installation,
    InstallMethod,
    Updater,
    common,
    detect_installation,
    detect_packager,
    package,
)

CURRENT = "0.10.0"
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
NEWER = "0.11.0"


class _Response:
    status: int
    data: bytes
    headers: dict[str, str]

    def __init__(
        self, status: int, data: bytes = b"", headers: dict[str, str] | None = None
    ) -> None:
        self.status = status
        self.data = data
        self.headers = headers or {}


class FakeReleases:
    """Serves `releases/latest` and the assets of every version, recording URLs."""

    def __init__(
        self, latest: str = NEWER, assets: dict[str, bytes] | None = None
    ) -> None:
        self.latest: str = latest
        self.assets: dict[str, bytes] = assets or {}
        self.digests: dict[str, str] = {}
        self.calls: list[str] = []

    def sums(self) -> bytes:
        lines = [
            f"{self.digests.get(name) or hashlib.sha256(data).hexdigest()}  {name}"
            for name, data in self.assets.items()
        ]
        return "\n".join(lines).encode()

    def handle(self, url: str) -> _Response:
        self.calls.append(url)
        if url == updater.LATEST_URL:
            return _Response(
                302,
                headers={"Location": f"{updater.RELEASES_URL}/tag/{self.latest}"},
            )
        name = url.rsplit("/", 1)[-1]
        if name == updater.CHECKSUMS_NAME:
            return _Response(200, self.sums())
        if name in self.assets:
            return _Response(200, self.assets[name])
        return _Response(404)


@pytest.fixture
def releases(monkeypatch: pytest.MonkeyPatch) -> FakeReleases:
    fake = FakeReleases()

    # A plain function on the class, so it receives the pool as `self` like the real method.
    def request(
        _pool: urllib3.PoolManager, method: str, url: str, **_kwargs: object
    ) -> _Response:
        assert method == "GET"
        return fake.handle(url)

    monkeypatch.setattr(urllib3.PoolManager, "request", request)
    return fake


@pytest.fixture(autouse=True)
def _current_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("terranova.commands.self.__version__", CURRENT)


def _freeze(
    monkeypatch: pytest.MonkeyPatch, executable: Path, system: str, machine: str
) -> None:
    """Pretend to run from a PyInstaller bundle at `executable` on `system/machine`."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", executable.as_posix())
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: machine)


def _bundle(path: Path, executable: str, marker: str) -> Path:
    """A fake onedir bundle whose files all contain `marker`."""
    (path / "_internal").mkdir(parents=True)
    (path / executable).write_text(marker)
    (path / "_internal" / "lib.so").write_text(marker)
    return path


def _tarball(marker: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name in ("terranova", "_internal/lib.so"):
            data = marker.encode()
            info = tarfile.TarInfo(f"./{name}")
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _zip(marker: str, executable: str = "terranova.exe") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(executable, marker)
        zf.writestr("_internal/lib.so", marker)
    return buf.getvalue()


def _darwin_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
) -> tuple[Path, Path]:
    """A macOS install at `prefix`, symlinked from `bin_dir`, with NEWER published."""
    prefix = _bundle(tmp_path / "opt" / "terranova", "terranova", "old")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "terranova").symlink_to(prefix / "terranova")
    _freeze(monkeypatch, bin_dir / "terranova", "Darwin", "arm64")
    releases.assets[f"terranova-{NEWER}-darwin-arm64.tar.gz"] = _tarball("new")
    return prefix, bin_dir


class TestVersions:
    @pytest.mark.parametrize(
        ("given", "expected"),
        [("1.2.3", "1.2.3"), ("v1.2.3", "1.2.3"), (" 0.11.0-dev ", "0.11.0-dev")],
    )
    def test_parse_version(self, given: str, expected: str) -> None:
        assert updater.parse_version(given) == expected

    @pytest.mark.parametrize("given", ["1.2", "latest", "1.2.3.4", ""])
    def test_parse_version_rejects(self, given: str) -> None:
        with pytest.raises(ValueError):
            _ = updater.parse_version(given)

    @pytest.mark.parametrize(
        ("candidate", "current", "newer"),
        [
            ("0.11.0", "0.10.0", True),
            ("0.10.0", "0.10.0", False),
            ("0.9.9", "0.10.0", False),
            ("0.10.1", "0.10.1-dev", True),
            ("0.10.0", "0.10.1-dev", False),
        ],
    )
    def test_is_newer(self, candidate: str, current: str, newer: bool) -> None:
        assert updater.is_newer(candidate, current) is newer


class TestDetectInstallation:
    def test_not_frozen(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        with pytest.raises(UnsupportedInstallMethodError):
            _ = detect_installation()

    @pytest.mark.posix_only
    def test_darwin_follows_bin_dir_symlink(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        assert detect_installation() == Installation(
            InstallMethod.TARBALL, prefix.resolve(), "arm64"
        )

    def test_windows(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _freeze(monkeypatch, tmp_path / "terranova.exe", "Windows", "AMD64")
        assert detect_installation() == Installation(
            InstallMethod.ZIP, tmp_path.resolve(), "amd64"
        )

    def test_linux_package(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(common, "_bundle_dir", lambda: Path("/opt/terranova"))
        _freeze(monkeypatch, Path("/opt/terranova/terranova"), "Linux", "aarch64")
        assert detect_installation() == Installation(
            InstallMethod.PACKAGE, Path("/opt/terranova"), "arm64"
        )

    def test_linux_outside_package_prefix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _freeze(monkeypatch, tmp_path / "terranova", "Linux", "x86_64")
        with pytest.raises(UnsupportedInstallMethodError):
            _ = detect_installation()

    def test_unsupported_platform(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _freeze(monkeypatch, tmp_path / "terranova", "FreeBSD", "x86_64")
        with pytest.raises(UnsupportedInstallMethodError):
            _ = detect_installation()


class TestDownload:
    def test_latest_version(self, releases: FakeReleases) -> None:
        releases.latest = "v1.2.3"
        assert Updater().latest_version() == "1.2.3"

    def test_latest_version_without_redirect(
        self, releases: FakeReleases, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handle(_url: str) -> _Response:
            return _Response(200, b"<html>")

        monkeypatch.setattr(releases, "handle", handle)
        with pytest.raises(SelfUpdateDownloadError):
            _ = Updater().latest_version()

    def test_verified(self, releases: FakeReleases) -> None:
        releases.assets["asset.zip"] = b"payload"
        assert Updater().download("asset.zip", NEWER) == b"payload"
        assert releases.calls == [
            f"{updater.RELEASES_URL}/download/{NEWER}/asset.zip",
            f"{updater.RELEASES_URL}/download/{NEWER}/SHA256SUMS",
        ]

    def test_checksum_mismatch(self, releases: FakeReleases) -> None:
        releases.assets["asset.zip"] = b"payload"
        releases.digests["asset.zip"] = "0" * 64
        with pytest.raises(SelfUpdateChecksumError):
            _ = Updater().download("asset.zip", NEWER)

    def test_missing_checksum(
        self, releases: FakeReleases, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        releases.assets["asset.zip"] = b"payload"
        monkeypatch.setattr(releases, "sums", lambda: b"")
        with pytest.raises(SelfUpdateDownloadError, match="no checksum"):
            _ = Updater().download("asset.zip", NEWER)

    @pytest.mark.usefixtures("releases")
    def test_missing_asset(self) -> None:
        with pytest.raises(SelfUpdateDownloadError, match="HTTP 404"):
            _ = Updater().download("asset.zip", NEWER)


@pytest.mark.posix_only
class TestTarball:
    def test_swaps_bundle(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, bin_dir = _darwin_install(tmp_path, monkeypatch, releases)
        Updater().update(detect_installation(), NEWER)

        assert (bin_dir / "terranova").read_text() == "new"
        assert (prefix / "_internal" / "lib.so").read_text() == "new"
        assert os.access(prefix / "terranova", os.X_OK)
        assert sorted(p.name for p in prefix.parent.iterdir()) == ["terranova"]

    def test_invalid_archive_keeps_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        releases.assets[f"terranova-{NEWER}-darwin-arm64.tar.gz"] = b"not a tarball"
        with pytest.raises(SelfUpdateDownloadError, match="invalid archive"):
            Updater().update(detect_installation(), NEWER)

        assert (prefix / "terranova").read_text() == "old"
        assert sorted(p.name for p in prefix.parent.iterdir()) == ["terranova"]

    def test_failed_swap_restores_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        real_rename = os.rename

        def rename(src: str | Path, dst: str | Path) -> None:
            if Path(src).name.startswith(".terranova-update-"):
                raise OSError("disk full")
            real_rename(src, dst)

        monkeypatch.setattr(os, "rename", rename)
        with pytest.raises(SelfUpdateInstallError, match="disk full"):
            Updater().update(detect_installation(), NEWER)

        assert (prefix / "terranova").read_text() == "old"
        assert sorted(p.name for p in prefix.parent.iterdir()) == ["terranova"]

    @pytest.mark.skipif(IS_ROOT, reason="root can write anywhere")
    def test_read_only_prefix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        prefix.parent.chmod(0o555)
        try:
            with pytest.raises(SelfUpdatePermissionError):
                Updater().update(detect_installation(), NEWER)
        finally:
            prefix.parent.chmod(0o755)
        assert releases.calls == []


class TestZip:
    @pytest.fixture
    def install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> Path:
        prefix = _bundle(tmp_path / "terranova", "terranova.exe", "old")
        _freeze(monkeypatch, prefix / "terranova.exe", "Windows", "AMD64")
        releases.assets[f"terranova-{NEWER}-windows-amd64.zip"] = _zip("new")
        return prefix

    def test_replaces_files(self, install: Path) -> None:
        Updater().update(detect_installation(), NEWER)

        assert (install / "terranova.exe").read_text() == "new"
        assert (install / "_internal" / "lib.so").read_text() == "new"
        # The old files are removable here, unlike a running `.exe` on Windows.
        assert sorted(p.name for p in install.iterdir()) == [
            "_internal",
            "terranova.exe",
        ]

    def test_failed_move_restores_install(
        self, install: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_replace = os.replace
        failed: list[Path] = []

        def replace(src: str | Path, dst: str | Path) -> None:
            # Fail once, moving the new `_internal/lib.so` in.
            if Path(dst) == install / "_internal" / "lib.so" and not failed:
                failed.append(Path(dst))
                raise PermissionError(13, "in use", str(dst))
            real_replace(src, dst)

        monkeypatch.setattr(os, "replace", replace)
        with pytest.raises(SelfUpdatePermissionError):
            Updater().update(detect_installation(), NEWER)

        assert failed
        assert (install / "terranova.exe").read_text() == "old"
        assert (install / "_internal" / "lib.so").read_text() == "old"
        assert sorted(p.name for p in install.iterdir()) == [
            "_internal",
            "terranova.exe",
        ]

    def test_archive_without_executable(
        self, install: Path, releases: FakeReleases
    ) -> None:
        releases.assets[f"terranova-{NEWER}-windows-amd64.zip"] = _zip("new", "other")
        with pytest.raises(SelfUpdateDownloadError, match="invalid archive"):
            Updater().update(detect_installation(), NEWER)
        assert (install / "terranova.exe").read_text() == "old"

    def test_cleanup_previous_update(self, install: Path) -> None:
        leftover = install / f"{updater.OLD_BUNDLE_MARKER}abc"
        (leftover / "_internal").mkdir(parents=True)
        (leftover / "terranova.exe").write_text("old")
        recent = install / f"{updater.OLD_BUNDLE_MARKER}def"
        recent.mkdir()
        stale = time.time() - updater.LEFTOVER_MIN_AGE_SECONDS - 1
        os.utime(leftover, (stale, stale))

        updater.cleanup_previous_update()

        assert not leftover.exists()
        # Possibly still in use by an update running right now.
        assert recent.exists()
        assert (install / "terranova.exe").exists()

    def test_swap_error_is_explained(
        self, install: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_replace = os.replace

        def replace(src: str | Path, dst: str | Path) -> None:
            if Path(dst).name == "terranova.exe" and Path(dst).parent == install:
                raise OSError(16, "sharing violation", str(dst))
            real_replace(src, dst)

        monkeypatch.setattr(os, "replace", replace)
        with pytest.raises(SelfUpdateInstallError, match="sharing violation"):
            Updater().update(detect_installation(), NEWER)

    def test_unwritable_install_dir_is_explained(
        self, install: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def mkdtemp(**_kwargs: object) -> str:
            raise PermissionError(13, "denied", str(install))

        monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
        with pytest.raises(SelfUpdatePermissionError):
            Updater().update(detect_installation(), NEWER)


class _FakeCommand:
    argv: list[list[str]] = []
    exit_code: int = 0

    def __init__(self, binary: str) -> None:
        self.__argv: list[str] = [binary]

    def args(self, *values: str) -> "_FakeCommand":
        self.__argv.extend(values)
        return self

    def inherit(self) -> "_FakeCommand":
        return self

    def exec(self) -> None:
        _FakeCommand.argv.append(self.__argv)
        if _FakeCommand.exit_code:
            raise ErrorReturnCode(" ".join(self.__argv), self.exit_code)


class TestPackage:
    PACKAGE: Installation = Installation(
        InstallMethod.PACKAGE, Path("/opt/terranova"), "amd64"
    )

    @pytest.fixture
    def tools(self, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
        def available(*names: str, uid: int = 1000) -> None:
            def which(name: str) -> str | None:
                return f"/usr/bin/{name}" if name in names else None

            monkeypatch.setattr(shutil, "which", which)
            monkeypatch.setattr(os, "geteuid", lambda: uid, raising=False)

        return available

    @pytest.mark.parametrize(
        ("names", "uid", "expected"),
        [
            (("dpkg", "apt-get", "sudo"), 1000, ("deb", "sudo apt-get install -y")),
            (("dpkg",), 0, ("deb", "dpkg -i")),
            (("rpm", "dnf"), 0, ("rpm", "dnf install -y")),
            (
                ("rpm", "zypper"),
                0,
                ("rpm", "zypper --non-interactive --no-gpg-checks install"),
            ),
            (("rpm", "yum"), 0, ("rpm", "yum install -y")),
            (("rpm",), 0, ("rpm", "rpm -U")),
        ],
    )
    def test_detect_packager(
        self,
        tools: Callable[..., None],
        names: tuple[str, ...],
        uid: int,
        expected: tuple[str, str],
    ) -> None:
        tools(*names, uid=uid)
        packager = detect_packager()
        assert (packager.kind, " ".join(packager.command)) == expected

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            (("dpkg", "apt-get"), "apt-get install -y --allow-downgrades"),
            (("dpkg",), "dpkg -i"),
            (("rpm", "dnf"), "dnf downgrade -y"),
            (
                ("rpm", "zypper"),
                "zypper --non-interactive --no-gpg-checks install --oldpackage",
            ),
            (("rpm", "yum"), "yum downgrade -y"),
            (("rpm",), "rpm -U --oldpackage"),
        ],
    )
    def test_downgrade_command(
        self, tools: Callable[..., None], names: tuple[str, ...], expected: str
    ) -> None:
        tools(*names, uid=0)
        argv = detect_packager().argv(Path("/tmp/terranova.pkg"), downgrade=True)
        assert " ".join(argv) == f"{expected} /tmp/terranova.pkg"

    def test_no_package_manager(self, tools: Callable[..., None]) -> None:
        tools("sudo")
        with pytest.raises(UnsupportedInstallMethodError):
            _ = detect_packager()

    def test_no_sudo(self, tools: Callable[..., None]) -> None:
        tools("dpkg")
        with pytest.raises(SelfUpdatePermissionError):
            _ = detect_packager()

    @pytest.mark.parametrize(
        ("names", "asset"),
        [
            (("dpkg", "apt-get"), f"terranova_{NEWER}_amd64.deb"),
            (("rpm", "dnf"), f"terranova-{NEWER}-1.x86_64.rpm"),
        ],
    )
    def test_installs_package(
        self,
        tools: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch,
        releases: FakeReleases,
        names: tuple[str, ...],
        asset: str,
    ) -> None:
        tools(*names, uid=0)
        monkeypatch.setattr(package, "Command", _FakeCommand)
        monkeypatch.setattr(_FakeCommand, "argv", [])
        releases.assets[asset] = b"package"

        Updater().update(self.PACKAGE, NEWER)

        [argv] = _FakeCommand.argv
        assert argv[0] == names[1]
        assert Path(argv[-1]).name == asset

    def test_package_manager_fails(
        self,
        tools: Callable[..., None],
        monkeypatch: pytest.MonkeyPatch,
        releases: FakeReleases,
    ) -> None:
        tools("dpkg", uid=0)
        monkeypatch.setattr(package, "Command", _FakeCommand)
        monkeypatch.setattr(_FakeCommand, "argv", [])
        monkeypatch.setattr(_FakeCommand, "exit_code", 100)
        releases.assets[f"terranova_{NEWER}_amd64.deb"] = b"package"
        with pytest.raises(SelfUpdateInstallError, match="code 100"):
            Updater().update(self.PACKAGE, NEWER)


class TestCommand:
    def test_check_up_to_date(self, releases: FakeReleases) -> None:
        releases.latest = CURRENT
        result = CliRunner().invoke(main, ["self", "update", "--check"])
        assert result.exit_code == 0, result.output
        assert "already up to date" in result.stdout

    def test_check_never_downgrades(self, releases: FakeReleases) -> None:
        releases.latest = "0.9.0"
        result = CliRunner().invoke(main, ["self", "update", "--check"])
        assert result.exit_code == 0, result.output

    @pytest.mark.usefixtures("releases")
    def test_check_update_available(self) -> None:
        result = CliRunner().invoke(main, ["self", "update", "--check"])
        assert result.exit_code == 1, result.output
        assert f"terranova {NEWER} is available" in result.stdout

    def test_check_pinned_version(self, releases: FakeReleases) -> None:
        result = CliRunner().invoke(
            main, ["self", "update", "--check", "--version", f"v{CURRENT}"]
        )
        assert result.exit_code == 0, result.output
        assert releases.calls == []

    def test_invalid_version(self) -> None:
        result = CliRunner().invoke(main, ["self", "update", "--version", "1.2"])
        assert result.exit_code == 2
        assert "isn't a valid version" in result.stderr

    def test_refuses_non_frozen(
        self, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        monkeypatch.delattr(sys, "frozen", raising=False)
        result = CliRunner().invoke(main, ["self", "update", "--yes"])
        assert result.exit_code == 1
        assert "can't update itself" in result.stderr
        assert releases.calls == []

    @pytest.mark.posix_only
    def test_up_to_date(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        _ = _darwin_install(tmp_path, monkeypatch, releases)
        releases.latest = CURRENT
        result = CliRunner().invoke(main, ["self", "update"])
        assert result.exit_code == 0, result.output
        assert "already up to date" in result.stdout

    @pytest.mark.posix_only
    def test_update(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        result = CliRunner().invoke(main, ["self", "update"], input="y\n")
        assert result.exit_code == 0, result.output
        assert f"Succeeded to update terranova to {NEWER}" in result.stdout
        assert (prefix / "terranova").read_text() == "new"

    @pytest.mark.posix_only
    @pytest.mark.parametrize(
        ("version", "downgrade"), [(NEWER, False), ("0.9.0", True)]
    )
    def test_pinned_version_downgrade_flag(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        releases: FakeReleases,
        version: str,
        downgrade: bool,
    ) -> None:
        _ = _darwin_install(tmp_path, monkeypatch, releases)
        calls: list[tuple[str, bool]] = []

        def fake_update(
            _self: Updater, _inst: Installation, target: str, *, downgrade: bool
        ) -> None:
            calls.append((target, downgrade))

        monkeypatch.setattr(Updater, "update", fake_update)
        result = CliRunner().invoke(
            main, ["self", "update", "--yes", "--version", version]
        )
        assert result.exit_code == 0, result.output
        assert calls == [(version, downgrade)]

    @pytest.mark.posix_only
    def test_declined(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        result = CliRunner().invoke(main, ["self", "update"], input="n\n")
        assert result.exit_code == 1
        assert (prefix / "terranova").read_text() == "old"

    @pytest.mark.posix_only
    def test_checksum_mismatch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, releases: FakeReleases
    ) -> None:
        prefix, _ = _darwin_install(tmp_path, monkeypatch, releases)
        releases.digests[f"terranova-{NEWER}-darwin-arm64.tar.gz"] = "0" * 64
        result = CliRunner().invoke(main, ["self", "update", "--yes"])
        assert result.exit_code == 1
        assert "Checksum mismatch" in result.stderr
        assert (prefix / "terranova").read_text() == "old"
