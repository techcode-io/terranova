import os
import textwrap
from pathlib import Path
from typing import Final

import pytest
from click.testing import CliRunner

from terranova.cli import main
from tests import PROJECT_TESTS_FIXTURES_DIR
from tests.conftest import FakeTerraform

_MANIFEST_WITH_DEPENDENCY: Final[str] = """
version: "1.0"
metadata:
  name: Consumer
  description: Consumes a shared dependency
dependencies:
  - source: shared_x/main.tf
    target: 00-provider.tf
"""

_MANIFEST_NO_DEPENDENCY: Final[str] = """
version: "1.0"
metadata:
  name: Consumer
  description: No dependencies
"""


def _build_conf_dir(tmp_path: Path, manifest_body: str) -> tuple[Path, Path]:
    conf_dir = tmp_path / "conf"
    consumer_dir = conf_dir / "resources" / "consumer"
    consumer_dir.mkdir(parents=True)
    (consumer_dir / "manifest.yml").write_text(textwrap.dedent(manifest_body))
    return conf_dir, consumer_dir


def _write_backend(consumer_dir: Path, block: str) -> None:
    (consumer_dir / "backend.tf").write_text(f"terraform {{\n  {block}\n}}\n")


def _write_shared_dependency(conf_dir: Path) -> None:
    shared_x = conf_dir / "shared" / "shared_x"
    shared_x.mkdir(parents=True)
    (shared_x / "main.tf").write_text("# shared provider config\n")


class TestInitSymlinks:
    def test_creates_symlinks_for_dependencies(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        _write_shared_dependency(conf_dir)

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0

        link = consumer_dir / "00-provider.tf"
        assert link.is_symlink()
        assert (
            link.resolve() == (conf_dir / "shared" / "shared_x" / "main.tf").resolve()
        )

    def test_removes_stale_symlinks_before_recreating(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        _write_shared_dependency(conf_dir)

        stale_target = tmp_path / "stale_target.txt"
        stale_target.write_text("stale")
        stale_link = consumer_dir / "stale_link.tf"
        stale_link.symlink_to(stale_target)

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert not stale_link.exists()

    def test_symlink_already_exists_ignored(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        _write_shared_dependency(conf_dir)

        # A regular (non-symlink) file already occupies the target path, so
        # the stale-symlink removal loop won't touch it, and os.symlink()
        # hits FileExistsError, which init() silently swallows.
        existing_file = consumer_dir / "00-provider.tf"
        existing_file.write_text("pre-existing regular file")

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert not existing_file.is_symlink()
        assert existing_file.read_text() == "pre-existing regular file"


class TestInitNestedSymlinks:
    _MANIFEST: Final[str] = """
version: "1.0"
metadata:
  name: Consumer
  description: Nested dependency targets
dependencies:
  - source: shared_x
    target: linked
  - source: shared_x/main.tf
    target: nested/00-provider.tf
  - source: shared_x/main.tf
    target: linked/extra.tf
"""

    def test_the_first_dependency_wins_a_shared_target(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        manifest = self._MANIFEST + (
            "  - source: other.tf\n    target: nested/00-provider.tf\n"
        )
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, manifest)
        _write_shared_dependency(conf_dir)
        _ = (conf_dir / "shared" / "other.tf").write_text("# other\n")
        # Running it again must not switch either
        for _run in range(2):
            result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
            assert result.exit_code == 0, result.output
            link = consumer_dir / "nested" / "00-provider.tf"
            shared = conf_dir / "shared" / "shared_x" / "main.tf"
            assert link.resolve() == shared.resolve()

    def test_replaces_an_outdated_nested_link(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, self._MANIFEST)
        _write_shared_dependency(conf_dir)
        (consumer_dir / "nested").mkdir()
        (consumer_dir / "nested" / "00-provider.tf").symlink_to(Path("../dangling.tf"))

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0, result.output
        link = consumer_dir / "nested" / "00-provider.tf"
        assert (
            link.resolve() == (conf_dir / "shared" / "shared_x" / "main.tf").resolve()
        )

    def test_never_replaces_a_link_inside_a_linked_directory(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, _ = _build_conf_dir(tmp_path, self._MANIFEST)
        _write_shared_dependency(conf_dir)
        # Reached through the `linked` dir link: it belongs to the shared dir
        shared_link = conf_dir / "shared" / "shared_x" / "extra.tf"
        shared_link.symlink_to("kept-as-is")

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0, result.output
        assert os.readlink(shared_link) == "kept-as-is"

    def test_never_replaces_a_link_inside_a_linked_directory_from_a_relative_conf_dir(
        self,
        runner: CliRunner,
        tmp_path: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # `init` changes to the group's directory: `conf` must not be read from there
        _ = fake_terraform_bin
        conf_dir, _ = _build_conf_dir(tmp_path, self._MANIFEST)
        _write_shared_dependency(conf_dir)
        shared_link = conf_dir / "shared" / "shared_x" / "extra.tf"
        shared_link.symlink_to("kept-as-is")
        monkeypatch.chdir(tmp_path)

        result = runner.invoke(main, args=["--conf-dir", "conf", "init"])
        assert result.exit_code == 0, result.output
        assert os.readlink(shared_link) == "kept-as-is"


class TestInitDirCleanup:
    def test_cleans_empty_outputs_templates_runbooks_dirs(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        for name in ["outputs", "templates", "runbooks"]:
            (consumer_dir / name).mkdir()

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        for name in ["outputs", "templates", "runbooks"]:
            assert not (consumer_dir / name).exists()

    def test_does_not_clean_non_empty_dirs(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        outputs_dir = consumer_dir / "outputs"
        outputs_dir.mkdir()
        (outputs_dir / "keep.txt").write_text("keep me")

        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert outputs_dir.exists()
        assert (outputs_dir / "keep.txt").exists()


class TestInitTerraformInvocation:
    def test_backend_config_key_uses_relative_path(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        _write_backend(consumer_dir, 'backend "s3" {\n    bucket = "b"\n  }')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "-backend-config=key=consumer" in fake_terraform_bin.captured_argv

    def test_backend_config_prefix_for_gcs(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        _write_backend(consumer_dir, 'backend "gcs" {\n    bucket = "b"\n  }')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        argv = fake_terraform_bin.captured_argv
        assert "-backend-config=prefix=consumer" in argv
        assert not any(arg.startswith("-backend-config=key=") for arg in argv)

    def test_backend_config_key_set_by_user_is_kept(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        _write_backend(consumer_dir, 'backend "s3" {\n    key = "mine"\n  }')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert not any(
            arg.startswith("-backend-config")
            for arg in fake_terraform_bin.captured_argv
        )

    def test_backend_from_shared_dependency(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, _ = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        shared_x = conf_dir / "shared" / "shared_x"
        shared_x.mkdir(parents=True)
        (shared_x / "main.tf").write_text('terraform {\n  backend "consul" {}\n}\n')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "-backend-config=path=consumer" in fake_terraform_bin.captured_argv

    @pytest.mark.parametrize("backend", ["", 'backend "local" {}'])
    def test_no_backend_config_for_local_state(
        self,
        runner: CliRunner,
        tmp_path: Path,
        fake_terraform_bin: FakeTerraform,
        backend: str,
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        _write_backend(consumer_dir, backend)
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert not any(
            arg.startswith("-backend-config")
            for arg in fake_terraform_bin.captured_argv
        )

    def test_cloud_is_left_to_its_workspace_mapping(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        _write_backend(
            consumer_dir,
            'cloud {\n    organization = "o"\n    workspaces {\n      tags = ["t"]\n    }\n  }',
        )
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "Cannot derive" not in result.output
        assert not any(
            arg.startswith("-backend-config")
            for arg in fake_terraform_bin.captured_argv
        )
        assert "TF_WORKSPACE" not in fake_terraform_bin.captured_env

    def test_unparseable_backend_aborts(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        (consumer_dir / "backend.tf").write_text('terraform {\n  backend "s3" {\n')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 1
        assert "Failed to detect the backend of consumer" in result.output
        assert "Cannot parse" in result.output
        assert not fake_terraform_bin.was_invoked

    def test_shared_http_backend_warns(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, _ = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        shared_x = conf_dir / "shared" / "shared_x"
        shared_x.mkdir(parents=True)
        (shared_x / "main.tf").write_text(
            'terraform {\n  backend "http" {\n    address = "http://x"\n  }\n}\n'
        )
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "Cannot derive a state location for consumer" in result.output
        assert not any(
            arg.startswith("-backend-config")
            for arg in fake_terraform_bin.captured_argv
        )

    def test_own_http_backend_doesnt_warn(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        _write_backend(consumer_dir, 'backend "http" {\n    address = "http://x"\n  }')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "Cannot derive" not in result.output

    def test_shared_key_is_overridden(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, _ = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        shared_x = conf_dir / "shared" / "shared_x"
        shared_x.mkdir(parents=True)
        (shared_x / "main.tf").write_text(
            'terraform {\n  backend "s3" {\n    key = "terraform.tfstate"\n  }\n}\n'
        )
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "-backend-config=key=consumer" in fake_terraform_bin.captured_argv

    @pytest.mark.parametrize(
        ("second_key", "collides"),
        [("terraform.tfstate", True), ("other.tfstate", False), (None, False)],
    )
    def test_copied_key_collision_warns(
        self,
        runner: CliRunner,
        tmp_path: Path,
        fake_terraform_bin: FakeTerraform,
        second_key: str | None,
        collides: bool,
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        other_dir = consumer_dir.parent / "other"
        other_dir.mkdir()
        (other_dir / "manifest.yml").write_text(
            textwrap.dedent(_MANIFEST_NO_DEPENDENCY)
        )
        _write_backend(
            consumer_dir, 'backend "s3" {\n    key = "terraform.tfstate"\n  }'
        )
        key = f'\n    key = "{second_key}"\n  ' if second_key else ""
        _write_backend(other_dir, f'backend "s3" {{{key}}}')
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        # Groups are initialized in no particular order
        assert ("is at the same location as" in result.output) == collides

    def test_shared_local_path_warns(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, _ = _build_conf_dir(tmp_path, _MANIFEST_WITH_DEPENDENCY)
        shared_x = conf_dir / "shared" / "shared_x"
        shared_x.mkdir(parents=True)
        (shared_x / "main.tf").write_text(
            'terraform {\n  backend "local" {\n    path = "/srv/state"\n  }\n}\n'
        )
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert "Cannot derive a state location for consumer" in result.output

    def test_no_backend_skips_detection(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, consumer_dir = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        # Neither parsed nor warned about: the backend isn't configured at all
        (consumer_dir / "backend.tf").write_text('terraform {\n  backend "http" {\n')
        result = runner.invoke(
            main, args=["--conf-dir", str(conf_dir), "init", "--no-backend"]
        )
        assert result.exit_code == 0
        argv = fake_terraform_bin.captured_argv
        assert "-backend=false" in argv
        assert not any(arg.startswith("-backend-config") for arg in argv)

    def test_flags_forwarded(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        conf_dir, _ = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        result = runner.invoke(
            main,
            args=[
                "--conf-dir",
                str(conf_dir),
                "init",
                "--migrate-state",
                "--no-backend",
                "--reconfigure",
                "--upgrade",
            ],
        )
        assert result.exit_code == 0
        argv = fake_terraform_bin.captured_argv
        assert "-migrate-state" in argv
        assert "-backend=false" in argv
        assert "-reconfigure" in argv
        assert "-upgrade" in argv


class TestInitFailAtEnd:
    def test_without_flag_stops_after_first(
        self, runner: CliRunner, fake_terraform_bin: FakeTerraform
    ) -> None:
        fake_terraform_bin.set_exit_code(1)
        fixture_dir = PROJECT_TESTS_FIXTURES_DIR / "plan_multi_group"
        result = runner.invoke(main, args=["--conf-dir", str(fixture_dir), "init"])
        assert result.exit_code == 1
        assert result.stdout.count("Initializing:") == 1

    def test_with_flag_continues_all_and_exits_1(
        self, runner: CliRunner, fake_terraform_bin: FakeTerraform
    ) -> None:
        fake_terraform_bin.set_exit_code(1)
        fixture_dir = PROJECT_TESTS_FIXTURES_DIR / "plan_multi_group"
        result = runner.invoke(
            main, args=["--conf-dir", str(fixture_dir), "init", "--fail-at-end"]
        )
        assert result.exit_code == 1
        assert result.stdout.count("Initializing:") == 2


class TestInitCwdRestoration:
    def test_cwd_restored_after_run(
        self, runner: CliRunner, tmp_path: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        conf_dir, _ = _build_conf_dir(tmp_path, _MANIFEST_NO_DEPENDENCY)
        cwd_before = os.getcwd()
        result = runner.invoke(main, args=["--conf-dir", str(conf_dir), "init"])
        assert result.exit_code == 0
        assert os.getcwd() == cwd_before
