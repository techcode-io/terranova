from __future__ import annotations

import base64
import json
import os
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast, override

import pytest

from terranova import backends
from terranova.binds import Git
from terranova.utils import IS_WINDOWS, log


class _CaseInsensitiveEnv(dict[str, str]):
    """Environment snapshot whose lookups ignore case, like Windows itself."""

    def __init__(self, env: dict[str, str]) -> None:
        super().__init__({key.upper(): value for key, value in env.items()})

    @override
    def __getitem__(self, key: str) -> str:
        return super().__getitem__(key.upper())

    @override
    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and super().__contains__(key.upper())


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "posix_only: needs POSIX tools, shebangs or file modes (skipped on Windows)",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if not IS_WINDOWS:
        return
    skip = pytest.mark.skip(reason="requires a POSIX environment")
    for item in items:
        if "posix_only" in item.keywords:
            item.add_marker(skip)


def commit_all(path: Path, message: str) -> None:
    """Stage everything in the git repo at `path` and commit it."""
    git = Git(path)
    git.add()
    git.commit(message, author=("test", "test@example.com"))


_FAKE_TERRAFORM_SCRIPT: Path = Path(__file__).with_name("fake_terraform.py")
"""The fake `terraform`, copied into each test's `PATH`."""


@pytest.fixture(autouse=True, scope="session")
def _hcl_parser_cache_file(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """
    Keep the compiled HCL grammar out of the user's home, and build it once per run.

    Under `xdist`, each worker's base temp dir sits in one shared by all workers: the
    cache goes there. Otherwise, the base temp dir may be anywhere (`--basetemp`).
    """
    base_temp = tmp_path_factory.getbasetemp()
    shared_temp = base_temp.parent if "PYTEST_XDIST_WORKER" in os.environ else base_temp
    cache_file = shared_temp / "hcl2-parser.bin"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backends, "hcl_parser_cache_file", lambda: cache_file)
        yield cache_file


@pytest.fixture(autouse=True)
def _reset_log() -> None:
    """Reset the ambient `log` before every test."""
    log.configure(debug=False)


@pytest.fixture
def resources_dir(tmp_path: Path) -> Path:
    return tmp_path / "resources"


@pytest.fixture
def plugin_cache_dir(tmp_path: Path) -> Path:
    return tmp_path / ".terraform" / "plugin-cache"


class FakeTerraform:
    """Test double for the `terraform` binary.

    Backed by a real executable script (in the spirit of tests/it/test_process.py
    swapping in "echo") so tests exercise real subprocess plumbing while still
    getting deterministic exit codes/stdout and captured argv/env.
    """

    def __init__(self, config_path: Path, capture_path: Path) -> None:
        self._config_path: Path = config_path
        self._capture_path: Path = capture_path

    def set_exit_code(self, code: int) -> None:
        self._update_config("exit_code", code)

    def set_exit_codes(self, codes: list[int]) -> None:
        """Exit with each of `codes` in turn, one per invocation, then `exit_code`."""
        self._update_config("exit_codes", codes)

    def set_stdouts(self, texts: list[str | None]) -> None:
        """Print each of `texts` in turn, one per invocation (`None`: the default)."""
        self._update_config("stdouts", texts)

    def set_state_pull(self, text: str) -> None:
        """Print `text` on `state pull`, unless `set_stdouts` says otherwise."""
        self._update_config("state_pull", text)

    def set_stdout(self, text: str) -> None:
        self._update_config("stdout", text)

    def set_out_bytes(self, data: bytes) -> None:
        """Configure the fake `-out=<path>` plan file content, base64-encoded."""
        self._update_config("out_bytes_b64", base64.b64encode(data).decode("ascii"))

    def _update_config(
        self, key: str, value: int | str | list[int] | list[str | None]
    ) -> None:
        config = cast(
            "dict[str, object]",
            json.loads(self._config_path.read_text()),
        )
        config[key] = value
        self._config_path.write_text(json.dumps(config))

    @property
    def captured_argv(self) -> list[str]:
        capture = cast("dict[str, object]", json.loads(self._capture_path.read_text()))
        return cast("list[str]", capture["argv"])

    @property
    def captured_env(self) -> dict[str, str]:
        capture = cast("dict[str, object]", json.loads(self._capture_path.read_text()))
        env = cast("dict[str, str]", capture["env"])
        # Python upper-cases environment names on Windows, so `TF_VAR_region` is captured
        # as `TF_VAR_REGION`: look names up case-insensitively there.
        return _CaseInsensitiveEnv(env) if IS_WINDOWS else env

    def _calls(self) -> list[dict[str, object]]:
        """Every invocation recorded so far, in order."""
        calls_path = Path(f"{self._capture_path}.calls")
        if not calls_path.exists():
            return []
        return [
            cast("dict[str, object]", json.loads(line))
            for line in calls_path.read_text().splitlines()
        ]

    @property
    def calls(self) -> list[tuple[list[str], Path]]:
        """`(argv, cwd)` of every invocation so far, in order."""
        return [
            (cast("list[str]", call["argv"]), Path(cast("str", call["cwd"])))
            for call in self._calls()
        ]

    @property
    def call_workspaces(self) -> list[tuple[str, str | None]]:
        """`(command, TF_WORKSPACE)` of every invocation so far, in order."""
        return [
            (cast("list[str]", call["argv"])[0], cast("str | None", call["workspace"]))
            for call in self._calls()
        ]

    @property
    def was_invoked(self) -> bool:
        return self._capture_path.exists()


@pytest.fixture
def fake_terraform_bin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> FakeTerraform:
    bin_dir = tmp_path / "fake_bin"
    bin_dir.mkdir(exist_ok=True)
    if IS_WINDOWS:
        # No shebangs on Windows: a `.cmd` shim, resolved through PATHEXT, runs the script.
        script_path = bin_dir / "terraform.py"
        script_path.write_text(_FAKE_TERRAFORM_SCRIPT.read_text())
        (bin_dir / "terraform.cmd").write_text(
            f'@"{sys.executable}" "%~dp0terraform.py" %*\r\n'
        )
    else:
        script_path = bin_dir / "terraform"
        script_path.write_text(_FAKE_TERRAFORM_SCRIPT.read_text())
        script_path.chmod(script_path.stat().st_mode | stat.S_IEXEC)

    config_path = tmp_path / "fake_terraform_config.json"
    config_path.write_text("{}")
    capture_path = tmp_path / "fake_terraform_capture.json"

    monkeypatch.setenv("TERRANOVA_TEST_CONFIG", str(config_path))
    monkeypatch.setenv("TERRANOVA_TEST_CAPTURE", str(capture_path))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    return FakeTerraform(config_path, capture_path)
