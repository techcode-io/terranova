from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.exceptions import Exit
from proclet import ErrorReturnCode

from terranova.binds import (
    ChangeSummary,
    Git,
    ResourceChange,
    Terraform,
    TerraformChangeError,
)
from terranova.exceptions import InvalidResourcesError, NoOutputsError
from tests.conftest import FakeTerraform, commit_all


class TestTerraformConstruction:
    def test_missing_terraform_binary_triggers_fatal_exit(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        plugin_cache_dir: Path,
    ) -> None:
        empty_bin = tmp_path / "empty_bin"
        empty_bin.mkdir()
        monkeypatch.setenv("PATH", str(empty_bin))
        with pytest.raises(Exit):
            Terraform(tmp_path, plugin_cache_dir)

    def test_plugin_cache_dir_created(
        self,
        tmp_path: Path,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
    ) -> None:
        _ = fake_terraform_bin
        Terraform(tmp_path, plugin_cache_dir)
        assert plugin_cache_dir.exists()


class TestTerraformCreateEnvFiltering:
    def test_allowed_prefixes_and_exact_names_forwarded(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
    ) -> None:
        monkeypatch.setenv("TF_FOO", "tf_value")
        monkeypatch.setenv("TERRANOVA_FOO", "terranova_value")
        monkeypatch.setenv("AWS_FOO", "aws_value")
        monkeypatch.setenv("ASDF_FOO", "asdf_value")
        monkeypatch.setenv("GCLOUD_PROJECT", "gcloud_value")
        monkeypatch.setenv("HOME", "/home/test")
        terraform = Terraform(tmp_path, plugin_cache_dir)
        terraform.graph()
        env = fake_terraform_bin.captured_env
        assert env["TF_FOO"] == "tf_value"
        assert env["TERRANOVA_FOO"] == "terranova_value"
        assert env["AWS_FOO"] == "aws_value"
        assert env["ASDF_FOO"] == "asdf_value"
        assert env["GCLOUD_PROJECT"] == "gcloud_value"
        assert env["HOME"] == "/home/test"

    def test_disallowed_env_vars_filtered_out(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
    ) -> None:
        monkeypatch.setenv("RANDOM_SECRET", "xyz")
        terraform = Terraform(tmp_path, plugin_cache_dir)
        terraform.graph()
        assert "RANDOM_SECRET" not in fake_terraform_bin.captured_env

    def test_azure_and_github_credentials_forwarded(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
    ) -> None:
        monkeypatch.setenv("ARM_CLIENT_ID", "client")
        monkeypatch.setenv("GITHUB_TOKEN", "token")
        monkeypatch.setenv("GITHUB_OTHER", "should_not_match")
        Terraform(tmp_path, plugin_cache_dir).graph()
        env = fake_terraform_bin.captured_env
        assert env["ARM_CLIENT_ID"] == "client"
        assert env["GITHUB_TOKEN"] == "token"
        assert "GITHUB_OTHER" not in env

    def test_pass_env_forwards_names_and_patterns(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
    ) -> None:
        monkeypatch.setenv("TERRANOVA_PASS_ENV", "DD_API_KEY, VAULT_*,")
        monkeypatch.setenv("DD_API_KEY", "key")
        monkeypatch.setenv("VAULT_ADDR", "addr")
        monkeypatch.setenv("DD_APP_KEY", "should_not_match")
        Terraform(tmp_path, plugin_cache_dir).graph()
        env = fake_terraform_bin.captured_env
        assert env["DD_API_KEY"] == "key"
        assert env["VAULT_ADDR"] == "addr"
        assert "DD_APP_KEY" not in env

    def test_gcp_env_vars_are_exact_match_not_prefix(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
    ) -> None:
        """
        The GCP/gcloud allowlist (`GOOGLE_CLOUD_PROJECT`, `GCLOUD_PROJECT`,
        etc.) is a fixed set of *exact* names, unlike TF_/TERRANOVA_/AWS_/
        ASDF_ which are prefix-matched. This guards against a future
        refactor accidentally turning it into a prefix match.
        """
        monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "exact")
        monkeypatch.setenv("GOOGLE_CLOUD_PROJECT_EXTRA", "should_not_match")
        terraform = Terraform(tmp_path, plugin_cache_dir)
        terraform.graph()
        env = fake_terraform_bin.captured_env
        assert env.get("GOOGLE_CLOUD_PROJECT") == "exact"
        assert "GOOGLE_CLOUD_PROJECT_EXTRA" not in env

    def test_tf_var_prefix_injected_from_variables(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        terraform = Terraform(
            tmp_path, plugin_cache_dir, variables={"region": "eu-west-1"}
        )
        terraform.graph()
        assert fake_terraform_bin.captured_env["TF_VAR_region"] == "eu-west-1"

    def test_tf_plugin_cache_dir_always_set(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        terraform = Terraform(tmp_path, plugin_cache_dir)
        terraform.graph()
        assert "TF_PLUGIN_CACHE_DIR" in fake_terraform_bin.captured_env

    def test_tf_log_debug_only_when_verbose(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        terraform = Terraform(tmp_path, plugin_cache_dir, verbose=True)
        terraform.graph()
        assert fake_terraform_bin.captured_env.get("TF_LOG") == "DEBUG"

    def test_tf_log_absent_when_not_verbose(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        terraform = Terraform(tmp_path, plugin_cache_dir)
        terraform.graph()
        assert "TF_LOG" not in fake_terraform_bin.captured_env


class TestTerraformInit:
    def test_init_default_args(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).init()
        assert fake_terraform_bin.captured_argv == ["init"]

    def test_init_all_flags(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).init(
            backend_config={"key": "v", "k2": "v2"},
            migrate_state=True,
            no_backend=True,
            reconfigure=True,
            upgrade=True,
            force_copy=True,
            input=False,
        )
        argv = fake_terraform_bin.captured_argv
        assert argv[0] == "init"
        assert "-input=false" in argv
        assert "-force-copy" in argv
        assert "-reconfigure" in argv
        assert "-upgrade" in argv
        assert "-migrate-state" in argv
        assert "-backend=false" in argv
        assert "-backend-config=key=v" in argv
        assert "-backend-config=k2=v2" in argv


class TestTerraformBackendProbe:
    def test_data_dir_is_forwarded(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        data_dir = tmp_path / "data"
        Terraform(tmp_path, plugin_cache_dir, data_dir=data_dir).init()
        assert fake_terraform_bin.captured_env["TF_DATA_DIR"] == data_dir.as_posix()

    def test_no_data_dir_by_default(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).init()
        assert "TF_DATA_DIR" not in fake_terraform_bin.captured_env

    def test_workspaces(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout("  default\n* dev\n\n")
        assert Terraform(tmp_path, plugin_cache_dir).workspaces() == ["default", "dev"]
        assert fake_terraform_bin.captured_argv == ["workspace", "list"]

    def test_workspaces_skip_other_lines(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout(
            "\nWarning: Deprecated parameter\n\nUse another one.\n\n* default\n"
        )
        assert Terraform(tmp_path, plugin_cache_dir).workspaces() == ["default"]

    def test_state_pull(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout("{}\n")
        assert Terraform(tmp_path, plugin_cache_dir).state_pull() == "{}"
        assert fake_terraform_bin.captured_argv == ["state", "pull"]


class TestTerraformValidate:
    def test_validate_success_returns_valid_result(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_exit_code(0)
        result = Terraform(tmp_path, plugin_cache_dir).validate()
        assert result.valid
        assert result.error_count == 0
        assert result.diagnostics == ()

    def test_validate_failure_returns_invalid_result_with_diagnostics(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_exit_code(1)
        result = Terraform(tmp_path, plugin_cache_dir).validate()
        assert not result.valid
        assert result.error_count == 1
        assert len(result.diagnostics) == 1
        assert result.diagnostics[0].severity == "error"

    def test_validate_appends_json_flag(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).validate()
        assert "-json" in fake_terraform_bin.captured_argv

    def test_validate_unparseable_report_raises_invalid_resources_error(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout("not valid json")
        with pytest.raises(InvalidResourcesError):
            Terraform(tmp_path, plugin_cache_dir).validate()

    def test_validate_non_object_report_raises_invalid_resources_error(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout("[1, 2, 3]")
        with pytest.raises(InvalidResourcesError):
            Terraform(tmp_path, plugin_cache_dir).validate()


class TestTerraformPlan:
    def _plan(
        self,
        tmp_path: Path,
        plugin_cache_dir: Path,
        *,
        input: bool = True,
        no_color: bool = False,
        parallelism: int | None = 10,
        detailed_exitcode: bool = False,
        out: Path | None = None,
    ) -> ChangeSummary:
        return Terraform(tmp_path, plugin_cache_dir).plan(
            input=input,
            no_color=no_color,
            parallelism=parallelism,
            detailed_exitcode=detailed_exitcode,
            out=out,
        )

    def test_plan_default_parallelism_omitted(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir)
        assert not any(
            a.startswith("-parallelism=") for a in fake_terraform_bin.captured_argv
        )

    def test_plan_custom_parallelism_included(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir, parallelism=4)
        assert "-parallelism=4" in fake_terraform_bin.captured_argv

    def test_plan_parallelism_none_omitted(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir, parallelism=None)
        assert not any(
            a.startswith("-parallelism=") for a in fake_terraform_bin.captured_argv
        )

    def test_plan_input_true(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir, input=True)
        assert "-input=true" in fake_terraform_bin.captured_argv

    def test_plan_input_false(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir, input=False)
        assert "-input=false" in fake_terraform_bin.captured_argv

    def test_plan_no_color_flag(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir, no_color=True)
        assert "-no-color" in fake_terraform_bin.captured_argv

    def test_plan_detailed_exitcode_flag(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir, detailed_exitcode=True)
        assert "-detailed-exitcode" in fake_terraform_bin.captured_argv

    def test_plan_with_changes_isnt_reported_as_an_error(
        self,
        tmp_path: Path,
        fake_terraform_bin: FakeTerraform,
        plugin_cache_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake_terraform_bin.set_stdout(
            '{"type":"planned_change","change":{"action":"create",'
            + '"resource":{"addr":"x.y"}}}\n'
        )
        fake_terraform_bin.set_exit_code(2)
        with pytest.raises(TerraformChangeError) as exc_info:
            self._plan(tmp_path, plugin_cache_dir, detailed_exitcode=True)
        assert exc_info.value.exit_code == 2
        assert not exc_info.value.summary.has_errors
        output = capsys.readouterr().out
        assert "Plan: 1 to add" in output
        assert "planned_change" not in output

        # Shown in parallel too, where the group counts as failed
        with pytest.raises(TerraformChangeError):
            _ = Terraform(tmp_path, plugin_cache_dir).plan(
                input=False,
                no_color=True,
                parallelism=None,
                detailed_exitcode=True,
                quiet=True,
            )
        assert "Plan: 1 to add" in capsys.readouterr().out

    def test_plan_out_path_included(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        out_path = tmp_path / "plan.tfplan"
        self._plan(tmp_path, plugin_cache_dir, out=out_path)
        assert f"-out={out_path.as_posix()}" in fake_terraform_bin.captured_argv

    def test_plan_appends_json_flag(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        self._plan(tmp_path, plugin_cache_dir)
        assert "-json" in fake_terraform_bin.captured_argv

    def test_plan_returns_change_summary(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout(
            '{"type":"change_summary","changes":{"add":2,"change":1,"remove":0}}\n'
        )
        summary = self._plan(tmp_path, plugin_cache_dir)
        assert summary.to_add == 2
        assert summary.to_change == 1
        assert summary.to_destroy == 0

    def test_plan_counts_planned_change_events(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        create = '{"type":"planned_change","change":{"action":"create"}}'
        update = '{"type":"planned_change","change":{"action":"update"}}'
        delete = '{"type":"planned_change","change":{"action":"delete"}}'
        fake_terraform_bin.set_stdout(f"{create}\n{update}\n{delete}\n{create}")
        summary = self._plan(tmp_path, plugin_cache_dir)
        assert summary.to_add == 2
        assert summary.to_change == 1
        assert summary.to_destroy == 1

    def test_plan_collects_resource_changes_from_planned_change_events(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "planned_change",
                            "change": {
                                "resource": {"addr": "aws_instance.foo"},
                                "action": "create",
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "planned_change",
                            "change": {
                                "resource": {"addr": "aws_instance.bar"},
                                "action": "replace",
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "planned_change",
                            "change": {
                                "resource": {"addr": "data.aws_ami.baz"},
                                "action": "read",
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "planned_change",
                            "change": {
                                "resource": {"addr": "aws_instance.unchanged"},
                                "action": "no-op",
                            },
                        }
                    ),
                ]
            )
        )
        summary = self._plan(tmp_path, plugin_cache_dir)
        assert summary.resources == (
            ResourceChange(address="aws_instance.foo", action="create"),
            ResourceChange(address="aws_instance.bar", action="replace"),
        )

    def test_plan_error_raises_terraform_change_error_with_summary(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout(
            '{"type":"diagnostic","@level":"error","@message":"boom"}\n'
        )
        fake_terraform_bin.set_exit_code(1)
        with pytest.raises(TerraformChangeError) as exc_info:
            self._plan(tmp_path, plugin_cache_dir)
        assert exc_info.value.exit_code == 1
        assert exc_info.value.summary.has_errors
        assert "boom" in exc_info.value.summary.diagnostics[0]

    def test_plan_error_with_no_json_diagnostic_falls_back_to_raw_output(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        """
        Terraform can fail without ever emitting a JSON `diagnostic` event (a
        crash before -json mode takes effect, a plain-text stderr message,
        ...). The failure must still carry an explanation instead of a bare,
        content-free `ChangeSummary`.
        """
        fake_terraform_bin.set_stdout("panic: unexpected nil pointer\nstack trace...")
        fake_terraform_bin.set_exit_code(1)
        with pytest.raises(TerraformChangeError) as exc_info:
            self._plan(tmp_path, plugin_cache_dir)
        assert exc_info.value.summary.has_errors
        assert "panic: unexpected nil pointer" in exc_info.value.summary.diagnostics[0]

    def test_plan_error_with_no_output_at_all_still_explains_exit_code(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_exit_code(1)
        with pytest.raises(TerraformChangeError) as exc_info:
            self._plan(tmp_path, plugin_cache_dir)
        assert exc_info.value.summary.has_errors
        assert "exited with code 1" in exc_info.value.summary.diagnostics[0]

    def test_plan_error_diagnostic_includes_nested_detail_not_just_summary(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        """
        Regression test: terraform's diagnostic events carry the generic
        summary at top-level (`@message`) and the actually useful explanation
        nested under `diagnostic.detail` (e.g. an external program's stderr).
        Only surfacing `@message` produces content-free, repeated-looking
        failures like three identical "External Program Execution Failed"
        lines with no way to tell them apart.
        """
        diagnostic_line = json.dumps(
            {
                "@level": "error",
                "@message": "Error: External Program Execution Failed",
                "type": "diagnostic",
                "diagnostic": {
                    "severity": "error",
                    "summary": "External Program Execution Failed",
                    "detail": (
                        "call to external.foo failed with unexpected error: "
                        'exit status 1. stderr: "connection refused: 10.0.0.5:443"'
                    ),
                },
            }
        )
        fake_terraform_bin.set_stdout(diagnostic_line + "\n")
        fake_terraform_bin.set_exit_code(1)
        with pytest.raises(TerraformChangeError) as exc_info:
            self._plan(tmp_path, plugin_cache_dir)
        message = exc_info.value.summary.diagnostics[0]
        assert "External Program Execution Failed" in message
        assert "connection refused: 10.0.0.5:443" in message


class TestTerraformApply:
    def test_apply_default_no_flags_is_interactive(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        """
        Without a saved plan or `-auto-approve`, terraform must be free to
        prompt for interactive approval on a real terminal - `-json` would
        disable that prompt outright, so it must be omitted here.
        """
        summary = Terraform(tmp_path, plugin_cache_dir).apply()
        argv = fake_terraform_bin.captured_argv
        assert argv[0] == "apply"
        assert "-json" not in argv
        assert summary == ChangeSummary()

    def test_apply_with_plan_arg(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).apply(plan="path/to/plan")
        argv = fake_terraform_bin.captured_argv
        assert "path/to/plan" in argv
        assert "-json" in argv

    def test_apply_puts_saved_plan_after_options(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        # Terraform rejects options placed after the positional saved plan
        Terraform(tmp_path, plugin_cache_dir).apply(
            plan="path/to/plan", auto_approve=True, target="aws_instance.foo"
        )
        argv = fake_terraform_bin.captured_argv
        assert argv[0] == "apply"
        assert argv[-1] == "path/to/plan"

    def test_apply_auto_approve_flag(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).apply(auto_approve=True)
        argv = fake_terraform_bin.captured_argv
        assert "-auto-approve" in argv
        assert "-json" in argv

    def test_apply_target_flag(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).apply(
            auto_approve=True, target="aws_instance.foo"
        )
        assert "-target=aws_instance.foo" in fake_terraform_bin.captured_argv

    def test_apply_returns_change_summary(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout(
            '{"type":"change_summary","changes":{"add":1,"change":0,"remove":0}}\n'
        )
        summary = Terraform(tmp_path, plugin_cache_dir).apply(auto_approve=True)
        assert summary.to_add == 1

    def test_apply_error_raises_terraform_change_error_with_summary(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout(
            '{"type":"diagnostic","@level":"error","@message":"apply boom"}\n'
        )
        fake_terraform_bin.set_exit_code(1)
        with pytest.raises(TerraformChangeError) as exc_info:
            Terraform(tmp_path, plugin_cache_dir).apply(auto_approve=True)
        assert exc_info.value.exit_code == 1
        assert "apply boom" in exc_info.value.summary.diagnostics[0]


class TestChangeSummaryRender:
    def test_no_diagnostics(self) -> None:
        summary = ChangeSummary(to_add=1, to_change=2, to_destroy=3)
        rendered = summary.render("group_a")
        assert "group_a" in rendered
        assert "1 to add" in rendered
        assert "2 to change" in rendered
        assert "3 to destroy" in rendered

    def test_resource_changes_rendered_under_summary_line(self) -> None:
        summary = ChangeSummary(
            to_add=1,
            to_change=0,
            to_destroy=1,
            resources=(
                ResourceChange(address="aws_instance.foo", action="create"),
                ResourceChange(address="aws_instance.bar", action="delete"),
            ),
        )
        rendered = summary.render("group_a")
        lines = rendered.splitlines()
        assert lines[0].startswith("group_a: Plan:")
        assert "aws_instance.foo" in lines[1]
        assert "+" in lines[1]
        assert "aws_instance.bar" in lines[2]
        assert "-" in lines[2]

    def test_with_diagnostics(self) -> None:
        summary = ChangeSummary(diagnostics=("something went wrong",))
        rendered = summary.render("group_a")
        assert "group_a" in rendered
        assert "something went wrong" in rendered

    def test_multiline_diagnostic_indents_every_line(self) -> None:
        summary = ChangeSummary(
            diagnostics=("summary line\ndetail line 1\ndetail line 2",)
        )
        rendered = summary.render("group_a")
        lines = rendered.splitlines()
        assert lines[3] == "  summary line"
        assert lines[4] == "  detail line 1"
        assert lines[5] == "  detail line 2"

    def test_diagnostic_header_ruled_and_contains_rel_path(self) -> None:
        summary = ChangeSummary(diagnostics=("boom",))
        rendered = summary.render("group_a")
        lines = rendered.splitlines()
        assert lines[0] == lines[2]  # matching rule above and below the header
        assert "group_a" in lines[1]


class TestTerraformOutput:
    def test_output_captures_stdout_via_stringio(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdout("captured-value")
        result = Terraform(tmp_path, plugin_cache_dir).output("some_name")
        assert result == "captured-value"
        assert fake_terraform_bin.captured_argv == ["output", "-raw", "some_name"]

    def test_warning_instead_of_a_value_raises(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        """Without outputs, terraform exits 0 with a warning on stdout."""
        fake_terraform_bin.set_stdouts(["Warning: No outputs found\n", "{}\n"])
        with pytest.raises(NoOutputsError):
            Terraform(tmp_path, plugin_cache_dir).output("some_name")

    def test_value_that_looks_like_the_warning_is_returned(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        fake_terraform_bin.set_stdouts(["No outputs found", '{"some_name": {}}'])
        result = Terraform(tmp_path, plugin_cache_dir).output("some_name")
        assert result == "No outputs found"


class TestTerraformOtherCommands:
    def test_graph_invokes_graph_arg(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).graph()
        assert fake_terraform_bin.captured_argv == ["graph"]

    def test_taint_invokes_taint_address_args(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).taint("aws_instance.foo")
        assert fake_terraform_bin.captured_argv == ["taint", "aws_instance.foo"]

    def test_untaint_invokes_untaint_address_args(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).untaint("aws_instance.foo")
        assert fake_terraform_bin.captured_argv == ["untaint", "aws_instance.foo"]

    def test_define_invokes_import_address_identifier_args(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).define("aws_instance.foo", "i-1234")
        assert fake_terraform_bin.captured_argv == [
            "import",
            "aws_instance.foo",
            "i-1234",
        ]

    def test_destroy_invokes_destroy_arg(
        self, tmp_path: Path, fake_terraform_bin: FakeTerraform, plugin_cache_dir: Path
    ) -> None:
        Terraform(tmp_path, plugin_cache_dir).destroy()
        assert fake_terraform_bin.captured_argv == ["destroy"]


class TestGitMove:
    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        (tmp_path / "group").mkdir()
        (tmp_path / "group" / "main.tf").write_text("# tracked\n")
        Git(tmp_path).init()
        commit_all(tmp_path, "initial")
        return tmp_path

    def test_is_tracked(self, repo: Path) -> None:
        (repo / "untracked").mkdir()
        (repo / "untracked" / "main.tf").write_text("")
        git = Git(repo)
        assert git.is_tracked(Path("group"))
        assert not git.is_tracked(Path("untracked"))

    def test_is_tracked_outside_a_repository(self, tmp_path: Path) -> None:
        with pytest.raises(ErrorReturnCode):
            _ = Git(tmp_path).is_tracked(Path("."))

    def test_mv_moves_untracked_files_along(self, repo: Path) -> None:
        (repo / "group" / ".terraform").mkdir()
        (repo / "team").mkdir()
        Git(repo).mv(Path("group"), Path("team/group"))
        assert not (repo / "group").exists()
        assert (repo / "team" / "group" / "main.tf").is_file()
        assert (repo / "team" / "group" / ".terraform").is_dir()
        assert Git(repo).is_tracked(Path("team/group/main.tf"))
