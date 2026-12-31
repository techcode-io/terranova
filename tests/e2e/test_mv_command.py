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
import json
import os
import subprocess
import textwrap
from pathlib import Path
from typing import Final

import pytest
from click.testing import CliRunner, Result

from terranova.binds import Git
from terranova.cli import main
from terranova.commands import mv as mv_command
from terranova.commands.init import init_resource_group
from tests.conftest import FakeTerraform, commit_all

_APP_MANIFEST: Final[str] = """
    version: "1.2"
    metadata:
      name: App
      description: d
    dependencies:
      - source: provider.tf
        target: 00-provider.tf
      - source: provider.tf
        target: nested/00-provider.tf
    imports:
      # a self-import, used by runbooks
      - from: app
        import: own
"""

_CONSUMER_MANIFEST: Final[str] = """
    # keep me
    version: "1.2"
    metadata:
      name: Consumer
      description: d
    imports:
      - from: "app"
        import: some_output
        as: input_var
      - from: other
        import: other_output
"""

_PLAIN_MANIFEST: Final[str] = """
    version: "1.2"
    metadata:
      name: Plain
      description: d
"""


def _flat(output: str) -> str:
    """`output` on one line, its margins and wrapping left out."""
    return " ".join(output.replace("│", " ").split())


def _has_line(output: str, text: str) -> bool:
    """Whether `output` has a line reading `text`, its margin left out."""
    return any(line.strip("│ ") == text for line in output.splitlines())


def _init_back(conf_dir: Path) -> str:
    """The recovery command pointing `app` back at its state."""
    return f"terranova --conf-dir {conf_dir.as_posix()} init app --reconfigure"


def _share_backend(conf_dir: Path, block: str) -> None:
    """Declare a backend in the dependency linked by `app`."""
    _ = (conf_dir / "shared" / "provider.tf").write_text(
        f"terraform {{\n  {block}\n}}\n"
    )


def _record(conf_dir: Path, backend_type: str, config: dict[str, str]) -> None:
    """Record the backend `app` is initialized on, as terraform does."""
    record = _resources(conf_dir) / "app" / ".terraform" / "terraform.tfstate"
    _ = record.write_text(
        json.dumps({"backend": {"type": backend_type, "config": config}})
    )


def _write_group(conf_dir: Path, rel_path: str, manifest: str) -> Path:
    group = conf_dir / "resources" / rel_path
    group.mkdir(parents=True)
    (group / "manifest.yml").write_text(textwrap.dedent(manifest).lstrip())
    return group


_STATE: Final[str] = '{"version": 4, "lineage": "abc", "resources": [{"type": "x"}]}'
"""A state holding something."""


@pytest.fixture(autouse=True)
def _applied(fake_terraform_bin: FakeTerraform) -> None:
    """Every state pulled holds something, unless a test says otherwise."""
    fake_terraform_bin.set_state_pull(_STATE)


@pytest.fixture
def conf_dir(tmp_path: Path) -> Path:
    """`app` (initialized), `consumer` importing from it, and `other`."""
    conf_dir = tmp_path / "conf"
    app = _write_group(conf_dir, "app", _APP_MANIFEST)
    (app / "main.tf").write_text("# app\n")
    (app / ".terraform").mkdir()
    (app / ".terraform" / "terraform.tfstate").write_text("{}")
    _write_group(conf_dir, "consumer", _CONSUMER_MANIFEST)
    _write_group(conf_dir, "other", _PLAIN_MANIFEST)
    (conf_dir / "shared").mkdir()
    # The state location is derived from the path of each group in a shared backend
    _share_backend(conf_dir, 'backend "s3" {}')
    # Dependency links, as `init` leaves them
    (app / "00-provider.tf").symlink_to(Path("../../shared/provider.tf"))
    (app / "nested").mkdir()
    (app / "nested" / "00-provider.tf").symlink_to(Path("../../../shared/provider.tf"))
    return conf_dir


def _mv(
    runner: CliRunner, conf_dir: Path, *args: str, stdin: str | None = None
) -> Result:
    return runner.invoke(
        main, args=["--conf-dir", str(conf_dir), "mv", *args], input=stdin
    )


def _resources(conf_dir: Path) -> Path:
    return conf_dir / "resources"


class TestMove:
    def test_moves_group_and_migrates_state(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output

        moved = _resources(conf_dir) / "team" / "app"
        assert not (_resources(conf_dir) / "app").exists()
        assert (moved / "main.tf").is_file()
        # Terraform's own data moves along, so it still knows the old backend
        assert (moved / ".terraform" / "terraform.tfstate").is_file()

        commands = [argv[0] for argv, _ in fake_terraform_bin.calls]
        # Checked, tried at the new location, migrated, verified
        assert commands == [
            "workspace",
            "state",
            "plan",
            "init",
            "plan",
            "init",
            "plan",
        ]
        calls = fake_terraform_bin.calls
        (plan_argv, plan_cwd), (trial_argv, trial_cwd) = calls[2], calls[3]
        (_, trial_plan_cwd), (init_argv, init_cwd), (_, verify_cwd) = calls[4:]
        assert "-detailed-exitcode" in plan_argv
        assert plan_cwd.resolve() == (_resources(conf_dir) / "app").resolve()
        # The trial keeps the state at the old key
        assert trial_cwd.resolve() == moved.resolve()
        assert trial_plan_cwd.resolve() == moved.resolve()
        assert "-backend-config=key=app" in trial_argv
        assert "-migrate-state" not in trial_argv
        assert init_cwd.resolve() == moved.resolve()
        assert verify_cwd.resolve() == moved.resolve()
        assert "-migrate-state" in init_argv
        assert "-force-copy" in init_argv
        assert "-backend-config=key=team/app" in init_argv
        # The local state moved along: there's no copy to delete
        assert "previous state" not in result.output

    def test_recreates_dependency_symlinks_at_new_depth(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        assert (
            runner.invoke(main, ["--conf-dir", str(conf_dir), "init", "app"]).exit_code
            == 0
        )

        result = _mv(runner, conf_dir, "app", "team/sub/app", "--yes")
        assert result.exit_code == 0, result.output

        provider = (conf_dir / "shared" / "provider.tf").resolve()
        moved = _resources(conf_dir) / "team" / "sub" / "app"
        for link in (moved / "00-provider.tf", moved / "nested" / "00-provider.tf"):
            assert link.is_symlink()
            assert link.resolve() == provider

    def test_rewrites_imports_pointing_at_the_group(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output

        consumer = (_resources(conf_dir) / "consumer" / "manifest.yml").read_text()
        assert consumer.startswith("# keep me\n")
        assert '- from: "team/app"' in consumer
        assert "- from: other" in consumer
        # The self-import follows the group
        app = (_resources(conf_dir) / "team" / "app" / "manifest.yml").read_text()
        assert "- from: team/app" in app
        assert "# a self-import, used by runbooks" in app

    def test_confirmation_declined_changes_nothing(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        result = _mv(runner, conf_dir, "app", "team/app", stdin="n\n")
        assert result.exit_code == 1
        assert (_resources(conf_dir) / "app").is_dir()
        assert not (_resources(conf_dir) / "team").exists()
        assert [argv[0] for argv, _ in fake_terraform_bin.calls] == [
            "workspace",
            "state",
            "plan",
        ]

    def test_confirmed_lets_terraform_prompt_for_the_copy(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        result = _mv(runner, conf_dir, "app", "team/app", stdin="y\n")
        assert result.exit_code == 0, result.output
        init_argv = fake_terraform_bin.calls[5][0]
        assert "-migrate-state" in init_argv
        assert "-force-copy" not in init_argv

    def test_dry_run_changes_nothing(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        consumer = _resources(conf_dir) / "consumer" / "manifest.yml"
        before = consumer.read_text()

        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output
        assert "Would move" in result.output
        assert "key `app` -> `team/app`" in result.output
        assert "Would rewrite imports of: consumer (1 entry)" in result.output
        assert "Would rewrite imports of: team/app (1 entry)" in result.output
        assert (_resources(conf_dir) / "app").is_dir()
        assert not (_resources(conf_dir) / "team").exists()
        assert consumer.read_text() == before
        assert not fake_terraform_bin.was_invoked


class TestMoveDestinationState:
    @pytest.fixture
    def remote_conf_dir(self, conf_dir: Path) -> Path:
        """`app` initialized on a remote backend, as `init` records it."""
        record = _resources(conf_dir) / "app" / ".terraform" / "terraform.tfstate"
        record.write_text(json.dumps({"backend": {"type": "s3", "config": {}}}))
        return conf_dir

    def test_checks_the_destination_key_in_a_throwaway_data_dir(
        self,
        runner: CliRunner,
        remote_conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        # Nothing at the destination key
        fake_terraform_bin.set_stdouts([None, None, None, None, None, ""])
        result = _mv(runner, remote_conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        commands = [argv[0] for argv, _ in fake_terraform_bin.calls]
        assert commands == [
            # Checked
            "workspace",
            "state",
            "plan",
            # The destination key, probed
            "init",
            "workspace",
            "state",
            # Tried at the new location, migrated, verified
            "init",
            "plan",
            "init",
            "plan",
        ]
        assert "previous state at backend key `app` was left in place" in result.output
        # The probe runs from the source, which is still in place, never
        # migrating a stray local state there nor prompting
        probe_argv, probe_cwd = fake_terraform_bin.calls[3]
        assert "-reconfigure" in probe_argv
        assert "-backend-config=key=team/app" in probe_argv
        assert probe_cwd.resolve() == (_resources(remote_conf_dir) / "app").resolve()

    def test_rejects_a_destination_key_holding_a_state(
        self,
        runner: CliRunner,
        remote_conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        fake_terraform_bin.set_stdouts(
            [
                None,
                None,
                None,
                None,
                "* default\n",
                '{"version": 4, "lineage": "abc", "resources": [{"type": "x"}]}',
            ]
        )
        result = _mv(runner, remote_conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "already holds a state" in result.output
        assert (_resources(remote_conf_dir) / "app").is_dir()
        assert not (_resources(remote_conf_dir) / "team").exists()
        assert [argv[0] for argv, _ in fake_terraform_bin.calls][-1] != "init"

    def test_rejects_a_destination_key_with_workspaces(
        self,
        runner: CliRunner,
        remote_conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        # The `dev` workspace holds a state at the key, the default one doesn't
        fake_terraform_bin.set_stdouts(
            [
                None,
                None,
                None,
                None,
                "* default\n  dev\n",
                "",
                '{"version": 4, "lineage": "abc", "resources": [{"type": "x"}]}',
            ]
        )
        result = _mv(runner, remote_conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "already holds a state" in result.output
        assert (_resources(remote_conf_dir) / "app").is_dir()
        assert fake_terraform_bin.call_workspaces[-2:] == [
            ("state", "default"),
            ("state", "dev"),
        ]

    def test_accepts_workspaces_listed_for_the_whole_backend(
        self,
        runner: CliRunner,
        remote_conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        # e.g. `pg`: other keys' workspaces are listed, with no state at this key
        fake_terraform_bin.set_stdouts(
            [None, None, None, None, "* default\n  staging\n", "", ""]
        )
        result = _mv(runner, remote_conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output

    def test_accepts_an_empty_state_created_by_the_backend(
        self,
        runner: CliRunner,
        remote_conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        # `gcs`, `azurerm`: pulling creates an empty state, with a lineage
        fake_terraform_bin.set_stdouts(
            [
                None,
                None,
                None,
                None,
                "* default\n",
                '{"version": 4, "serial": 1, "lineage": "new", "outputs": {}, '
                + '"resources": []}',
            ]
        )
        result = _mv(runner, remote_conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output

    def test_accepts_the_empty_state_placeholder(
        self,
        runner: CliRunner,
        remote_conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        # What `state pull` prints when the key holds no state
        fake_terraform_bin.set_stdouts(
            [
                None,
                None,
                None,
                None,
                "* default\n",
                '{"version": 4, "serial": 0, "lineage": ""}',
            ]
        )
        result = _mv(runner, remote_conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        assert (_resources(remote_conf_dir) / "team" / "app").is_dir()


class TestMoveInGitRepository:
    def test_uses_git_mv(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        repo = conf_dir.parent
        (repo / ".gitignore").write_text(".terraform\n")
        Git(repo).init()
        commit_all(repo, "initial")

        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        assert "(git mv)" in result.output

        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        # Staged as a rename, so the history is kept
        assert (
            "R  conf/resources/app/main.tf -> conf/resources/team/app/main.tf" in status
        )
        assert (_resources(conf_dir) / "team" / "app" / ".terraform").is_dir()


class TestMovePreflight:
    @pytest.mark.parametrize(
        ("source", "destination", "message"),
        [
            ("missing", "elsewhere", "isn't a resource group"),
            ("app", "other", "already exists"),
            ("app", "app/sub", "is inside the source"),
            ("app", "other/sub", "inside the resource group `other`"),
            ("app", "../outside", "isn't inside the resources directory"),
            ("app", "/abs/path", "is absolute"),
            ("app", ".", "isn't inside the resources directory"),
        ],
    )
    def test_rejects_invalid_paths(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        source: str,
        destination: str,
        message: str,
    ) -> None:
        result = _mv(runner, conf_dir, source, destination, "--yes")
        assert result.exit_code == 1
        assert message in result.output
        assert (_resources(conf_dir) / "app").is_dir()
        assert not fake_terraform_bin.was_invoked

    def test_treats_an_empty_tf_data_dir_as_unset(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _ = fake_terraform_bin
        monkeypatch.setenv("TF_DATA_DIR", "")
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output
        assert "Would rewrite imports of: consumer" in result.output

    def test_skips_an_unreadable_manifest(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        _write_group(conf_dir, "broken", "imports: [unclosed\n")
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output
        assert "Skipping `broken`" in result.output
        assert "Would rewrite imports of: consumer" in result.output

    @pytest.mark.parametrize("data_dir", [None, "tfdata"])
    def test_ignores_downloaded_modules(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
        data_dir: str | None,
    ) -> None:
        # A module may come with a `manifest.yml` and `..` sources of its own
        _ = fake_terraform_bin
        if data_dir:
            monkeypatch.setenv("TF_DATA_DIR", data_dir)
        module = (
            _resources(conf_dir) / "app" / (data_dir or ".terraform") / "modules" / "m"
        )
        module.mkdir(parents=True)
        _ = (module / "manifest.yml").write_text(textwrap.dedent(_PLAIN_MANIFEST))
        _ = (module / "main.tf").write_text('module "x" {\n  source = "../../x"\n}\n')
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output

    def test_rejects_a_source_containing_groups(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _write_group(conf_dir, "app/child", _PLAIN_MANIFEST)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "contains other resource groups: `app/child`" in result.output
        assert not fake_terraform_bin.was_invoked

    def test_rejects_an_uninitialized_source(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        fake_terraform_bin.set_exit_code(1)
        result = _mv(runner, conf_dir, "other", "team/other", "--yes")
        assert result.exit_code == 1
        assert "isn't initialized" in result.output
        assert (_resources(conf_dir) / "other").is_dir()
        assert [argv[0] for argv, _ in fake_terraform_bin.calls] == ["workspace"]

    def test_rejects_a_source_missing_dependency_links(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Planned without them, it wouldn't be the configuration migrated
        (_resources(conf_dir) / "app" / "nested" / "00-provider.tf").unlink()
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "isn't initialized" in result.output
        assert not fake_terraform_bin.was_invoked

    def test_accepts_a_regular_file_at_a_dependency_target(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # `init` keeps it as it is, so the group is initialized nonetheless
        _ = fake_terraform_bin
        link = _resources(conf_dir) / "app" / "nested" / "00-provider.tf"
        link.unlink()
        _ = link.write_text("# committed copy\n")
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output

    def test_accepts_parent_references_inside_the_group(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        module = _resources(conf_dir) / "app" / "modules" / "a"
        module.mkdir(parents=True)
        _ = (module / "main.tf").write_text(
            'module "b" {\n  source = "../b"\n}\n'
            + 'locals {\n  f = "${path.module}/../../files/x.json"\n}\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output

    def test_moves_a_group_without_terraform_dir(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Default local backend and built-in providers only: init creates no `.terraform`
        _ = fake_terraform_bin
        result = _mv(runner, conf_dir, "other", "team/other", "--yes")
        assert result.exit_code == 0, result.output
        assert (_resources(conf_dir) / "team" / "other" / "manifest.yml").is_file()

    def test_rejects_pending_changes(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        fake_terraform_bin.set_exit_codes([0, 0, 2])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "has pending changes in the workspaces `default`" in result.output
        assert (_resources(conf_dir) / "app").is_dir()
        assert [argv[0] for argv, _ in fake_terraform_bin.calls] == [
            "workspace",
            "state",
            "plan",
        ]

    def test_plans_every_workspace(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        fake_terraform_bin.set_stdouts(["* default\n  prod\n"])
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 2])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "has pending changes in the workspaces `prod`" in result.output
        # Each workspace is selected in turn, then the environment is restored
        assert fake_terraform_bin.call_workspaces == [
            ("workspace", None),
            ("state", "default"),
            ("state", "prod"),
            ("plan", "default"),
            ("plan", "prod"),
        ]
        assert "TF_WORKSPACE" not in os.environ

    def test_skips_a_workspace_this_group_has_nothing_in(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # e.g. `pg`: `staging` is another group's, so it isn't planned here
        fake_terraform_bin.set_stdouts(["* default\n  staging\n", None, ""])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        assert ("plan", "staging") not in fake_terraform_bin.call_workspaces

    def test_rejects_a_destination_leading_outside_through_a_link(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        tmp_path: Path,
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (_resources(conf_dir) / "ext").symlink_to(outside)
        result = _mv(runner, conf_dir, "app", "ext/app", "--yes")
        assert result.exit_code == 1
        assert "leads outside of the resources directory" in result.output
        assert (_resources(conf_dir) / "app").is_dir()
        assert not list(outside.iterdir())
        assert not fake_terraform_bin.was_invoked

    def test_rejects_a_source_reached_through_a_link_leading_outside(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        tmp_path: Path,
    ) -> None:
        outside = tmp_path / "outside"
        group = outside / "app"
        group.mkdir(parents=True)
        (group / "manifest.yml").write_text(textwrap.dedent(_PLAIN_MANIFEST))
        (_resources(conf_dir) / "ext").symlink_to(outside)
        result = _mv(runner, conf_dir, "ext/app", "app2", "--yes")
        assert result.exit_code == 1
        assert "leads outside of the resources directory" in result.output
        assert group.is_dir()
        assert not fake_terraform_bin.was_invoked

    @pytest.mark.parametrize(
        ("link", "target", "source"),
        [("lnk", "app", "lnk"), ("alias", "team", "alias/inner")],
    )
    def test_rejects_a_source_reached_through_a_link(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        link: str,
        target: str,
        source: str,
    ) -> None:
        _ = _write_group(conf_dir, "team/inner", _PLAIN_MANIFEST)
        (_resources(conf_dir) / link).symlink_to(Path(target))
        result = _mv(runner, conf_dir, source, "sub/moved", "--yes")
        assert result.exit_code == 1
        output = _flat(result.output)
        assert f"goes through the symbolic link `{link}`" in output
        assert f"its real path is `{source.replace(link, target)}`" in output
        assert (_resources(conf_dir) / link).is_symlink()
        assert not fake_terraform_bin.was_invoked

    def test_rejects_a_destination_reached_through_a_link(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Later commands would find it, and compute its key, at `team/app`
        (_resources(conf_dir) / "team").mkdir()
        (_resources(conf_dir) / "link").symlink_to("team")
        result = _mv(runner, conf_dir, "app", "link/app", "--yes")
        assert result.exit_code == 1
        output = _flat(result.output)
        assert "`link/app` goes through the symbolic link `link`" in output
        assert "its real path is `team/app`" in output
        assert (_resources(conf_dir) / "app").is_dir()
        assert not fake_terraform_bin.was_invoked

    def test_reminds_that_runbook_scripts_arent_checked(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        reminder = "run by the runbooks of `app` aren't checked"
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert reminder not in _flat(result.output)
        manifest = _resources(conf_dir) / "app" / "manifest.yml"
        _ = manifest.write_text(
            manifest.read_text() + "runbooks:\n  - name: r\n    entrypoint: ./go.sh\n"
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output
        assert reminder in _flat(result.output)

    def test_rejects_a_source_inside_another_group(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _write_group(conf_dir, "other/inner", _PLAIN_MANIFEST)
        result = _mv(runner, conf_dir, "other/inner", "inner", "--dry-run")
        assert result.exit_code == 1
        assert "The source `other/inner` is inside the resource group `other`" in (
            result.output
        )
        assert not fake_terraform_bin.was_invoked

    def test_ignores_a_workspace_selected_by_the_user(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("TF_WORKSPACE", "prod")
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        assert fake_terraform_bin.call_workspaces == [
            ("workspace", None),
            ("state", "default"),
            ("plan", "default"),
            ("init", None),
            ("plan", "default"),
            ("init", None),
            ("plan", "default"),
        ]
        assert os.environ["TF_WORKSPACE"] == "prod"

    def test_reads_imports_from_the_planned_workspace(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        (_resources(conf_dir) / "consumer" / ".terraform").mkdir()
        fake_terraform_bin.set_stdouts(["* default\n  prod\n"])
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 0, 0, 0, 0, 2])
        result = _mv(runner, conf_dir, "consumer", "team/consumer", "--yes")
        assert result.exit_code == 1
        # Both imports of `consumer` are read in the workspace being planned
        assert fake_terraform_bin.call_workspaces == [
            ("workspace", None),
            ("state", "default"),
            ("state", "prod"),
            ("output", "default"),
            ("output", "default"),
            ("plan", "default"),
            ("output", "prod"),
            ("output", "prod"),
            ("plan", "prod"),
        ]

    def test_plans_default_when_no_workspace_has_a_state(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # e.g. never applied: its plan is still checked, before and after
        fake_terraform_bin.set_state_pull("")
        fake_terraform_bin.set_stdouts(["* default\n  dev\n"])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        plans = [
            w for command, w in fake_terraform_bin.call_workspaces if command == "plan"
        ]
        # Checked, tried, verified
        assert plans == ["default", "default", "default"]

    def test_skips_every_workspace_without_state(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Applied in `dev` only: the empty `default` has nothing to lose
        fake_terraform_bin.set_stdouts(["* default\n  dev\n", ""])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        plans = [
            w for command, w in fake_terraform_bin.call_workspaces if command == "plan"
        ]
        assert plans == ["dev", "dev", "dev"]

    def test_verifies_the_same_workspaces_after_the_move(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Not listed again: a workspace whose state didn't come along must show
        _ = fake_terraform_bin
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        commands = [argv[0] for argv, _ in fake_terraform_bin.calls]
        assert commands.count("workspace") == 1
        assert commands[-1] == "plan"

    @pytest.mark.parametrize(
        "runbook",
        [
            "{name: r, entrypoint: make, workdir: ../../tools}",
            "{name: r, entrypoint: make, workdir: sub, args: [../../../x]}",
            "{name: r, entrypoint: ../../tools/run.sh}",
            "{name: r, entrypoint: sh, args: [-c, ../../tools/run.sh]}",
            "{name: r, entrypoint: sh, env: [{name: X, value: ../../tools/x}]}",
            "{name: r, entrypoint: terraform, args: [--var-file=../../common.tfvars]}",
            "{name: r, entrypoint: sh, args: [-c, 'X=a,../../tools/x run']}",
        ],
    )
    def test_rejects_parent_references_in_runbooks(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        runbook: str,
    ) -> None:
        _ = fake_terraform_bin
        manifest = _resources(conf_dir) / "app" / "manifest.yml"
        _ = manifest.write_text(manifest.read_text() + f"runbooks:\n  - {runbook}\n")
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`manifest.yml`" in result.output

    @pytest.mark.parametrize(
        ("destination", "runbook", "accepted"),
        [
            # Runbooks run in `<group>/runbooks/<workdir>`: these stay in the group
            ("team/app", "{name: r, entrypoint: sh, args: [../run.sh]}", True),
            ("team/app", "{name: r, entrypoint: ../../x, workdir: a/b}", True),
            # The same place from a destination with the same parent...
            ("app2", "{name: r, entrypoint: ../../tools/x}", True),
            # ...unless the group is named on the way
            ("app2", "{name: r, entrypoint: ../../app/x}", False),
            ("app2", "{name: r, entrypoint: ../../app/../x}", False),
            # An absolute `workdir` doesn't move
            ("team/app", "{name: r, entrypoint: ../x, workdir: /opt/tools}", True),
        ],
    )
    def test_resolves_runbook_paths_from_where_they_run(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        destination: str,
        runbook: str,
        accepted: bool,
    ) -> None:
        _ = fake_terraform_bin
        manifest = _resources(conf_dir) / "app" / "manifest.yml"
        _ = manifest.write_text(manifest.read_text() + f"runbooks:\n  - {runbook}\n")
        result = _mv(runner, conf_dir, "app", destination, "--dry-run")
        assert (result.exit_code == 0) is accepted, result.output

    def test_rejects_references_to_a_path_with_spaces(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        _ = _write_group(conf_dir, "my app", _PLAIN_MANIFEST)
        other = _resources(conf_dir) / "other"
        _ = (other / "main.tf").write_text('locals {\n  x = file("../my app/x")\n}\n')
        result = _mv(runner, conf_dir, "my app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`other/main.tf`" in result.output

    def test_an_interpolation_amid_a_path_isnt_its_start(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # That's `../shared/app`, not `../app`
        _ = fake_terraform_bin
        other = _resources(conf_dir) / "other"
        _ = (other / "main.tf").write_text(
            'locals {\n  x = file("../shared/${var.x}/../app")\n}\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output

    @pytest.mark.parametrize(
        ("group", "argument", "accepted"),
        [
            # From `shared/runbooks`, wherever the group is
            ("app", "../../shared/vars.yml", True),
            ("app", "../../resources/app/x", False),
            ("other", "../../resources/app/x", False),
            # Not `resources/app/x`, as it would read from `other/runbooks`
            ("other", "../../app/x", True),
        ],
    )
    def test_resolves_runbook_paths_from_a_linked_directory(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        group: str,
        argument: str,
        accepted: bool,
    ) -> None:
        _ = fake_terraform_bin
        (conf_dir / "shared" / "runbooks").mkdir()
        group_dir = _resources(conf_dir) / group
        (group_dir / "runbooks").symlink_to(Path("../../shared/runbooks"))
        manifest = group_dir / "manifest.yml"
        _ = manifest.write_text(
            manifest.read_text()
            + f"runbooks:\n  - {{name: r, entrypoint: sh, args: [{argument}]}}\n"
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert (result.exit_code == 0) is accepted, result.output

    @pytest.mark.parametrize(
        "runbook",
        [
            "{name: r, entrypoint: make, workdir: ../../app/tools}",
            "{name: r, entrypoint: sh, args: [../../app/run.sh]}",
        ],
    )
    def test_rejects_runbooks_of_other_groups_reaching_into_the_source(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        runbook: str,
    ) -> None:
        _ = fake_terraform_bin
        manifest = _resources(conf_dir) / "other" / "manifest.yml"
        _ = manifest.write_text(manifest.read_text() + f"runbooks:\n  - {runbook}\n")
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`other/manifest.yml`" in result.output

    @pytest.mark.parametrize(
        "reference",
        [
            '"../app/modules/x"',
            '"${path.module}/../app"',
            '"${ path.module }/../app/x"',
            '"${abspath(path.module)}/../app/x"',
            '"${local.root}/../app/x"',
            '"../app/modules/${var.flavor}"',
            '"${path.module}/../app/files/${terraform.workspace}.json"',
            # Through it, not ending in it: `app/..` stops resolving too
            '"../app/../shared/x.json"',
        ],
    )
    def test_rejects_references_from_other_groups(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        reference: str,
    ) -> None:
        _ = fake_terraform_bin
        consumer = _resources(conf_dir) / "consumer" / "main.tf"
        _ = consumer.write_text(f'module "x" {{\n  source = {reference}\n}}\n')
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "Paths inside `app` are referenced from outside" in result.output
        assert "`consumer/main.tf`" in result.output

    @pytest.mark.parametrize(
        "before",
        [
            "# don't \"quote\n",
            '// odd "quote\n',
            '/* odd " quote */\n',
            'locals {\n  m = "${lookup(var.m, "k")}/../x"\n}\n',
            'locals {\n  m = "%{if var.x}"y"%{endif}"\n}\n',
        ],
    )
    def test_finds_references_after_tricky_syntax(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        before: str,
    ) -> None:
        _ = fake_terraform_bin
        consumer = _resources(conf_dir) / "consumer" / "main.tf"
        _ = consumer.write_text(
            before + 'module "x" {\n  source = "../app/modules/x"\n}\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`consumer/main.tf`" in result.output

    def test_finds_references_after_a_heredoc(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        consumer = _resources(conf_dir) / "consumer" / "main.tf"
        _ = consumer.write_text(
            "locals {\n  s = <<-EOT\n    it's \"odd # x\n  EOT\n}\n"
            + 'module "x" {\n  source = "../app/modules/x"\n}\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`consumer/main.tf`" in result.output

    def test_finds_references_after_a_heredoc_with_crlf(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        consumer = _resources(conf_dir) / "consumer" / "main.tf"
        _ = consumer.write_bytes(
            b"locals {\r\n  s = <<EOF\r\nhello\r\nEOF\r\n}\r\n"
            + b'module "x" {\r\n  source = "../app/modules/x"\r\n}\r\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`consumer/main.tf`" in result.output

    def test_survives_a_link_back_to_an_ancestor(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        (_resources(conf_dir) / "consumer" / "loop").symlink_to("..")
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output

    def test_rejects_references_from_files_linked_into_other_groups(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        shared = conf_dir / "shared" / "mods.tf"
        _ = shared.write_text('module "x" {\n  source = "../app/modules/x"\n}\n')
        (_resources(conf_dir) / "consumer" / "00-mods.tf").symlink_to(
            Path("../../shared/mods.tf")
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`consumer/00-mods.tf`" in result.output

    @pytest.mark.parametrize(
        ("dependency", "exit_code"),
        [
            ("../resources/app/common.tf", 1),
            ("../resources/app", 1),
            # Through a link of the shared dir
            ("linked/common.tf", 1),
            ("../resources/application/common.tf", 0),
            # `init` links to the normalized path, which isn't in the source
            ("../resources/app/../other/common.tf", 0),
        ],
    )
    def test_rejects_dependencies_of_other_groups_inside_the_source(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        dependency: str,
        exit_code: int,
    ) -> None:
        _ = fake_terraform_bin
        if dependency.startswith("linked/"):
            (conf_dir / "shared" / "linked").symlink_to(Path("../resources/app"))
        manifest = _resources(conf_dir) / "other" / "manifest.yml"
        _ = manifest.write_text(
            manifest.read_text()
            + f"dependencies:\n  - source: {dependency}\n    target: common.tf\n"
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == exit_code, result.output
        assert ("`other/manifest.yml`" in result.output) == bool(exit_code)

    @pytest.mark.parametrize(
        ("target", "exit_code"),
        [
            ("../../app/nested", 1),
            ("../../app/main.tf", 1),
            # Through it: `app/..` doesn't resolve once it moved
            ("../../app/../other", 1),
            ("../../other", 0),
            # Leads nowhere already
            ("../../app/missing", 0),
        ],
    )
    def test_rejects_links_of_other_groups_into_the_source(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        target: str,
        exit_code: int,
    ) -> None:
        _ = fake_terraform_bin
        modules = _resources(conf_dir) / "consumer" / "modules"
        modules.mkdir()
        (modules / "net").symlink_to(Path(target))
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == exit_code, result.output
        assert ("`consumer/modules/net`" in result.output) == bool(exit_code)

    @pytest.mark.parametrize(
        ("rel_path", "reference", "exit_code"),
        [
            ("resources/modules/m/main.tf", "../../app/x.json", 1),
            ("resources/modules/m/main.tf", "../../other/x.json", 0),
            ("shared/modules/m/main.tf", "../../../resources/app/x.json", 1),
            # Leads nowhere near the source from there
            ("shared/modules/m/main.tf", "../../app/x.json", 0),
        ],
    )
    def test_rejects_references_from_files_out_of_any_group(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        rel_path: str,
        reference: str,
        exit_code: int,
    ) -> None:
        _ = fake_terraform_bin
        module = conf_dir / rel_path
        module.parent.mkdir(parents=True)
        _ = module.write_text(
            f'locals {{\n  x = file("${{path.module}}/{reference}")\n}}\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == exit_code, result.output
        assert ("modules/m/main.tf`" in result.output) == bool(exit_code)

    def test_rejects_links_out_of_any_group_into_the_source(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        (_resources(conf_dir) / "modules").mkdir()
        (_resources(conf_dir) / "modules" / "net").symlink_to(Path("../app/nested"))
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 1
        assert "`modules/net`" in result.output

    @pytest.mark.parametrize(
        ("target", "destination", "exit_code"),
        [
            ("../../../shared/provider.tf", "team/app", 1),
            # Same depth
            ("../../../shared/provider.tf", "app2", 0),
            # Within the group, but by its name
            ("../main.tf", "team/app", 0),
            ("../../app/main.tf", "app2", 1),
            # Leads nowhere already
            ("../../../shared/missing", "team/app", 0),
        ],
    )
    def test_rejects_links_of_the_group_broken_at_the_destination(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        target: str,
        destination: str,
        exit_code: int,
    ) -> None:
        _ = fake_terraform_bin
        runbooks = _resources(conf_dir) / "app" / "runbooks"
        runbooks.mkdir()
        (runbooks / "deploy").symlink_to(Path(target))
        result = _mv(runner, conf_dir, "app", destination, "--dry-run")
        assert result.exit_code == exit_code, result.output
        assert ("`runbooks/deploy`" in result.output) == bool(exit_code)

    @pytest.mark.parametrize(("inside", "exit_code"), [(True, 1), (False, 0)])
    def test_checks_absolute_links_of_the_group(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        inside: bool,
        exit_code: int,
    ) -> None:
        _ = fake_terraform_bin
        app = _resources(conf_dir) / "app"
        (app / "runbooks").mkdir()
        target = app / "main.tf" if inside else conf_dir / "shared" / "provider.tf"
        (app / "runbooks" / "deploy").symlink_to(target.absolute())
        result = _mv(runner, conf_dir, "app", "app2", "--dry-run")
        assert result.exit_code == exit_code, result.output

    def test_accepts_references_elsewhere_from_other_groups(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        consumer = _resources(conf_dir) / "consumer" / "main.tf"
        _ = consumer.write_text(
            'module "x" {\n  source = "../other/modules/x"\n}\n'
            + 'locals {\n  name = "app"\n  sibling = "../application"\n'
            + '  any = "../${var.group}/x"\n}\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output

    def test_skips_a_manifest_not_in_utf8(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        latin = _resources(conf_dir) / "latin"
        latin.mkdir()
        _ = (latin / "manifest.yml").write_bytes(
            b'version: "1.2"\nmetadata:\n  name: Caf\xe9\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--dry-run")
        assert result.exit_code == 0, result.output
        assert "Skipping `latin`" in result.output

    def test_rejects_imports_that_cant_be_rewritten(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # It does import from `app`: moving would leave it broken
        manifest = textwrap.dedent(_CONSUMER_MANIFEST).replace(
            "metadata:", "metadata: {}\nmetadata:", 1
        )
        _write_group(conf_dir, "dup", manifest)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "can't be rewritten" in _flat(result.output)
        assert (_resources(conf_dir) / "app").is_dir()
        assert not fake_terraform_bin.was_invoked

    def test_accepts_parent_references_when_the_parent_stays(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _ = fake_terraform_bin
        app = _resources(conf_dir) / "app"
        (app / "vpc.tf").write_text('module "vpc" {\n  source = "../modules/vpc"\n}\n')
        result = _mv(runner, conf_dir, "app", "app2", "--dry-run")
        assert result.exit_code == 0, result.output

    def test_rejects_a_failing_plan(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        fake_terraform_bin.set_exit_code(1)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "Failed to plan `app`" in result.output
        assert (_resources(conf_dir) / "app").is_dir()


class TestMoveTrial:
    """The group is tried at its destination, with the state still at the old key."""

    def _assert_put_back(self, conf_dir: Path, before: dict[str, str]) -> None:
        resources = _resources(conf_dir)
        assert (resources / "app" / "main.tf").is_file()
        # Nor its parent, which would be refused as an existing destination
        assert not (resources / "team").exists()
        # Manifests as they were, byte for byte
        for rel_path, content in before.items():
            assert (resources / rel_path).read_text() == content

    def _manifests(self, conf_dir: Path) -> dict[str, str]:
        resources = _resources(conf_dir)
        return {
            rel: (resources / rel).read_text()
            for rel in ("app/manifest.yml", "consumer/manifest.yml")
        }

    @pytest.mark.parametrize(
        ("exit_codes", "reason"),
        [
            # Checked, then the trial plan reports changes (a path resolving
            # elsewhere), or the trial `init` fails (a missing module)
            ([0, 0, 0, 0, 2], "its plan reports changes in: default"),
            ([0, 0, 0, 1], "terraform failed there"),
        ],
    )
    def test_puts_everything_back_when_the_group_breaks_there(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        exit_codes: list[int],
        reason: str,
    ) -> None:
        before = self._manifests(conf_dir)
        fake_terraform_bin.set_exit_codes(exit_codes)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        output = _flat(result.output)
        assert "doesn't work from `team/app`" in output
        assert reason in output
        assert "Everything was put back" in output
        self._assert_put_back(conf_dir, before)
        # No state was migrated, and the group was initialized back in place
        calls = fake_terraform_bin.calls
        assert not any("-migrate-state" in argv for argv, _ in calls)
        last_argv, last_cwd = calls[-1]
        assert last_argv[0] == "init"
        assert "-backend-config=key=app" in last_argv
        assert last_cwd.resolve() == (_resources(conf_dir) / "app").resolve()
        # The dependency links point at the shared files again
        assert (_resources(conf_dir) / "app" / "00-provider.tf").resolve().is_file()

    def test_puts_everything_back_when_interrupted(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _ = fake_terraform_bin
        before = self._manifests(conf_dir)

        plan = mv_command._workspaces_with_changes  # pyright: ignore[reportPrivateUsage]
        plans: list[None] = []

        def interrupt_the_trial(*args: object) -> list[str]:
            # The pre-flight plan runs, the one at the new location is interrupted
            plans.append(None)
            if len(plans) == 2:
                raise KeyboardInterrupt
            return plan(*args)  # pyright: ignore[reportArgumentType]

        monkeypatch.setattr(mv_command, "_workspaces_with_changes", interrupt_the_trial)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "Interrupted while trying to try the group" in _flat(result.output)
        self._assert_put_back(conf_dir, before)

    @pytest.mark.parametrize("tracked", [False, True])
    def test_puts_the_files_back_when_interrupted_just_after_moving_them(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
        tracked: bool,
    ) -> None:
        _ = fake_terraform_bin
        before = self._manifests(conf_dir)
        rename = os.rename
        if tracked:
            _ = subprocess.run(["git", "init", "-q", str(conf_dir)], check=True)
            commit_all(conf_dir, "init")

        def interrupted_move(*_args: object) -> None:
            # `git mv` renames, then updates its index: interrupted in between
            rename(_resources(conf_dir) / "app", _resources(conf_dir) / "team" / "app")
            raise KeyboardInterrupt

        if tracked:
            git_mv = Git.mv
            moves: list[None] = []

            def interrupt_the_first(git: Git, src: Path, dst: Path) -> None:
                moves.append(None)
                if len(moves) == 1:
                    interrupted_move()
                git_mv(git, src, dst)

            monkeypatch.setattr(Git, "mv", interrupt_the_first)
        else:
            renames: list[None] = []

            def interrupt_the_first_rename(src: Path, dst: Path) -> None:
                renames.append(None)
                if len(renames) == 1:
                    interrupted_move()
                rename(src, dst)

            monkeypatch.setattr(
                "terranova.commands.mv.os.rename", interrupt_the_first_rename
            )
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "Interrupted while trying to move the files" in _flat(result.output)
        self._assert_put_back(conf_dir, before)
        if tracked:
            status = subprocess.run(
                ["git", "-C", str(conf_dir), "status", "--porcelain"],
                check=True,
                capture_output=True,
                text=True,
            )
            assert status.stdout == ""

    def test_prints_recovery_when_putting_back_fails(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
    ) -> None:
        # Checked, the trial plan reports changes, then `init` back fails too
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 2, 1])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "trying to put everything back" in _flat(result.output)
        # Why it was refused in the first place isn't lost
        assert "its plan reports changes in: default" in _flat(result.output)
        assert _has_line(result.output, _init_back(conf_dir))

    @pytest.mark.parametrize(
        "exit_codes",
        # The trial fails, then `init` back works, or not
        [[0, 0, 0, 1], [0, 0, 0, 1, 1]],
    )
    def test_puts_back_the_links_removed_by_init(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        exit_codes: list[int],
    ) -> None:
        notes = _resources(conf_dir) / "app" / "notes"
        notes.symlink_to(Path("../../shared"))
        fake_terraform_bin.set_exit_codes(exit_codes)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert notes.is_symlink()
        assert Path(os.readlink(notes)) == Path("../../shared")

    def test_keeps_a_parent_directory_that_existed(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        (_resources(conf_dir) / "team").mkdir()
        fake_terraform_bin.set_exit_codes([0, 0, 0, 1])
        result = _mv(runner, conf_dir, "app", "team/sub/app", "--yes")
        assert result.exit_code == 1
        assert (_resources(conf_dir) / "team").is_dir()
        assert not (_resources(conf_dir) / "team" / "sub").exists()

    def test_removes_the_created_parents_when_the_files_cant_move(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _ = fake_terraform_bin

        def fail(*_args: object) -> None:
            raise OSError("read-only")

        monkeypatch.setattr("terranova.commands.mv.os.rename", fail)
        result = _mv(runner, conf_dir, "app", "team/sub/app", "--yes")
        assert result.exit_code == 1
        assert (_resources(conf_dir) / "app").is_dir()
        assert not (_resources(conf_dir) / "team").exists()


class TestMoveRecovery:
    def test_failed_migration_prints_recovery(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Checked, tried, then the migration fails
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 0, 1])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "trying to migrate the backend state" in result.output
        assert _has_line(result.output, "mv team/app app")
        assert _has_line(result.output, _init_back(conf_dir))
        # Imports were rewritten for the trial: how to point them back is shown
        consumer = (_resources(conf_dir) / "consumer" / "manifest.yml").read_text()
        assert '- from: "team/app"' in consumer
        assert "# point `imports[].from` back at `app` in:" in result.output
        assert "git checkout" not in result.output

    def test_recovery_commands_are_quoted(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        spaced = conf_dir.rename(conf_dir.with_name("my conf"))
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 0, 1])
        result = _mv(runner, spaced, "app", "my team/app", "--yes")
        assert result.exit_code == 1
        assert _has_line(result.output, f"cd '{_resources(spaced).as_posix()}'")
        assert _has_line(result.output, "mv 'my team/app' app")
        assert _has_line(result.output, "rmdir 'my team'")
        assert _has_line(
            result.output,
            f"terranova --conf-dir '{spaced.as_posix()}' init app --reconfigure",
        )

    def test_changes_after_the_move_print_recovery(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Checked, tried, migrated, then the verification reports changes
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 0, 0, 2])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "reports changes in: default" in result.output
        # A local state moved along, and is the only one: never to be deleted
        assert "delete the state" not in _flat(result.output)
        assert "# point `imports[].from` back at `app` in:" in result.output
        assert "team/app/manifest.yml" in result.output
        assert "consumer/manifest.yml" in result.output
        assert _has_line(result.output, "mv team/app app")
        assert _has_line(result.output, _init_back(conf_dir))

    def test_a_copied_remote_state_is_to_be_deleted_before_moving_again(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        record = _resources(conf_dir) / "app" / ".terraform" / "terraform.tfstate"
        _ = record.write_text(json.dumps({"backend": {"type": "s3", "config": {}}}))
        # Checked, nothing at the destination key, tried, migrated, then changes
        fake_terraform_bin.set_stdouts([None, None, None, None, None, ""])
        fake_terraform_bin.set_exit_codes([0, 0, 0, 0, 0, 0, 0, 0, 0, 2])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        output = _flat(result.output)
        assert "delete the state copied at the backend key `team/app`" in output

    def test_interrupted_migration_prints_recovery(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _ = fake_terraform_bin
        init = init_resource_group

        def interrupt(*args: object, **kwargs: object) -> None:
            if kwargs.get("migrate_state"):
                raise KeyboardInterrupt
            init(*args, **kwargs)  # pyright: ignore[reportArgumentType]

        monkeypatch.setattr(mv_command, "init_resource_group", interrupt)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "trying to migrate the backend state" in result.output
        assert _has_line(result.output, "mv team/app app")


class TestMoveStateLocation:
    """The state follows the group with the setting its backend expects, if any."""

    @pytest.mark.parametrize(
        ("block", "config", "expected"),
        [
            (
                'backend "gcs" {}',
                {"prefix": "app"},
                "-backend-config=prefix=team/app",
            ),
            (
                'backend "pg" {}',
                {"schema_name": "app"},
                "-backend-config=schema_name=team_app_",
            ),
        ],
    )
    def test_migrates_with_the_setting_of_the_backend(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        block: str,
        config: dict[str, str],
        expected: str,
    ) -> None:
        _share_backend(conf_dir, block)
        _record(conf_dir, block.split('"')[1], config)
        # Nothing at the destination
        fake_terraform_bin.set_stdouts([None, None, None, None, None, ""])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output

        (attribute, value), *_ = config.items()
        assert f"previous state at backend {attribute} `{value}`" in _flat(
            result.output
        )
        inits = [argv for argv, _ in fake_terraform_bin.calls if argv[0] == "init"]
        settings = [
            [arg for arg in argv if arg.startswith("-backend-config")] for argv in inits
        ]
        probe, trial, migration = settings
        assert trial == [f"-backend-config={attribute}={value}"]
        assert len(probe) == 1
        assert probe[0].startswith(expected)
        assert migration == probe

    @pytest.mark.parametrize(
        ("block", "config"),
        [
            ('backend "s3" {\n    key = "legacy"\n  }', {"key": "legacy"}),
            ('backend "http" {\n    address = "http://x"\n  }', {}),
            ('cloud {\n    workspaces {\n      name = "app"\n    }\n  }', {}),
        ],
    )
    def test_leaves_a_state_whose_location_isnt_derived(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        block: str,
        config: dict[str, str],
    ) -> None:
        _share_backend(conf_dir, "")
        _ = (_resources(conf_dir) / "app" / "backend.tf").write_text(
            f"terraform {{\n  {block}\n}}\n"
        )
        _record(conf_dir, "cloud" if "cloud" in block else block.split('"')[1], config)
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        assert "Will not migrate the state" in _flat(result.output)
        assert "previous state" not in result.output

        # The state found at the destination would be its own: it isn't probed, and
        # nothing is left to migrate after the trial (`cloud` rejects these options)
        calls = [argv for argv, _ in fake_terraform_bin.calls]
        assert [argv[0] for argv in calls] == [
            "workspace",
            "state",
            "plan",
            "init",
            "plan",
        ]
        assert calls[3] == ["init"]

    def test_recovery_of_a_state_left_in_place_doesnt_reconfigure(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _share_backend(conf_dir, "cloud {}")
        _record(conf_dir, "cloud", {})
        # The trial `init` fails, then the one putting back
        fake_terraform_bin.set_exit_codes([0, 0, 0, 1, 1])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "init app" in _flat(result.output)
        assert "--reconfigure" not in result.output

    def test_a_state_not_at_the_location_of_its_block_is_refused(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Initialized when the path took precedence over the block
        _share_backend(conf_dir, "")
        _ = (_resources(conf_dir) / "app" / "backend.tf").write_text(
            'terraform {\n  backend "s3" {\n    key = "legacy"\n  }\n}\n'
        )
        _record(conf_dir, "s3", {"key": "app"})
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "with the backend key `app`, not with `legacy`" in _flat(result.output)
        assert "init" not in [argv[0] for argv, _ in fake_terraform_bin.calls]

    def test_an_unparseable_backend_changes_nothing(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        _share_backend(conf_dir, "")
        _ = (_resources(conf_dir) / "app" / "backend.tf").write_text(
            'terraform {\n  backend "s3" {\n'
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "to detect its backend" in _flat(result.output)
        assert (_resources(conf_dir) / "app").is_dir()
        assert not fake_terraform_bin.was_invoked


class TestMoveBackendRecord:
    def test_unreadable_record_is_refused(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        record = _resources(conf_dir) / "app" / ".terraform" / "terraform.tfstate"
        record.write_text("not json")
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        assert "can't be read" in result.output
        assert (_resources(conf_dir) / "app").is_dir()
        assert "init" not in [argv[0] for argv, _ in fake_terraform_bin.calls]

    def test_a_state_at_another_key_is_refused(
        self, runner: CliRunner, conf_dir: Path, fake_terraform_bin: FakeTerraform
    ) -> None:
        # Its directory was renamed by hand, without `init`
        record = _resources(conf_dir) / "app" / ".terraform" / "terraform.tfstate"
        _ = record.write_text(
            json.dumps({"backend": {"type": "s3", "config": {"key": "old/app"}}})
        )
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 1
        output = _flat(result.output)
        assert "initialized with the backend key `old/app`" in output
        assert "`terranova init app --migrate-state`" in output
        assert "--reconfigure" not in output
        assert (_resources(conf_dir) / "app").is_dir()
        assert "init" not in [argv[0] for argv, _ in fake_terraform_bin.calls]

    def test_record_is_read_from_tf_data_dir(
        self,
        runner: CliRunner,
        conf_dir: Path,
        fake_terraform_bin: FakeTerraform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("TF_DATA_DIR", "tfdata")
        data_dir = _resources(conf_dir) / "app" / "tfdata"
        data_dir.mkdir()
        (data_dir / "terraform.tfstate").write_text(
            json.dumps({"backend": {"type": "s3", "config": {}}})
        )
        # Nothing at the destination key
        fake_terraform_bin.set_stdouts([None, None, None, None, None, ""])
        result = _mv(runner, conf_dir, "app", "team/app", "--yes")
        assert result.exit_code == 0, result.output
        # The destination key was checked, as the backend isn't local
        commands = [argv[:2] for argv, _ in fake_terraform_bin.calls]
        assert commands.index(["init", "-input=false"]) < len(commands) - 2
