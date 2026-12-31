import json
import textwrap
from pathlib import Path

import hcl2.parser
import pytest

from terranova.backends import (
    BackendBlock,
    StatePlacement,
    detect_backend,
    hcl_parser_cache_file,
    state_placement,
)
from terranova.exceptions import InvalidResourcesError

_GCS = BackendBlock("gcs", frozenset({"bucket"}), frozenset({("bucket", "b")}))


def _write(work_dir: Path, name: str, content: str) -> None:
    (work_dir / name).write_text(textwrap.dedent(content))


class TestDetectBackend:
    def test_no_file(self, tmp_path: Path) -> None:
        assert detect_backend(tmp_path) is None

    def test_no_backend_block(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "main.tf",
            """
            terraform {
              required_version = ">= 1.4.0"
            }
            resource "terraform_data" "x" {
              input = "${var.a}-{b}"
            }
            """,
        )
        assert detect_backend(tmp_path) is None

    def test_backend_with_attributes(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "backend.tf",
            """
            terraform {
              required_version = ">= 1.4.0"
              backend "s3" {
                bucket = "my-bucket" # inline comment {
                region = "us-east-1"
                assume_role = {
                  role_arn = "arn:aws:iam::123:role/x"
                }
              }
            }
            """,
        )
        backend = detect_backend(tmp_path)
        assert backend == BackendBlock(
            "s3",
            frozenset({"bucket", "region", "assume_role"}),
            # Nested objects aren't settings
            frozenset({("bucket", "my-bucket"), ("region", "us-east-1")}),
        )

    def test_single_line_block(self, tmp_path: Path) -> None:
        _write(tmp_path, "backend.tf", 'terraform { backend "gcs" { bucket = "b" } }')
        assert detect_backend(tmp_path) == _GCS

    def test_commented_out_backend_is_ignored(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "backend.tf",
            """
            terraform {
              # backend "s3" {}
              // backend "gcs" {}
              /*
              backend "consul" {}
              */
              backend "local" {
                path = "http://not-a-comment"
              }
            }
            """,
        )
        assert detect_backend(tmp_path) == BackendBlock(
            "local",
            frozenset({"path"}),
            frozenset({("path", "http://not-a-comment")}),
        )

    def test_backend_outside_terraform_block_is_ignored(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "main.tf",
            """
            resource "x" "y" {
              cloud {
                enabled = true
              }
            }
            """,
        )
        assert detect_backend(tmp_path) is None

    def test_cloud_block_with_tags(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "main.tf",
            """
            terraform {
              cloud {
                organization = "org"
                workspaces {
                  tags = ["app"]
                }
              }
            }
            """,
        )
        assert detect_backend(tmp_path) == BackendBlock(
            "cloud",
            frozenset({"organization", "workspaces"}),
            frozenset({("organization", "org")}),
        )

    def test_remote_backend_with_nested_block(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "main.tf",
            """
            terraform {
              backend "remote" {
                organization = "org"
                workspaces { name = "prod" }
              }
            }
            """,
        )
        assert detect_backend(tmp_path) == BackendBlock(
            "remote",
            frozenset({"organization", "workspaces"}),
            frozenset({("organization", "org")}),
            pinned_workspace=True,
        )

    def test_json_syntax(self, tmp_path: Path) -> None:
        (tmp_path / "backend.tf.json").write_text(
            json.dumps({"terraform": {"backend": {"gcs": {"bucket": "b"}}}})
        )
        assert detect_backend(tmp_path) == _GCS

    def test_json_syntax_cloud_as_lists(self, tmp_path: Path) -> None:
        (tmp_path / "backend.tf.json").write_text(
            json.dumps({"terraform": [{"cloud": [{"workspaces": [{"name": "prod"}]}]}]})
        )
        assert detect_backend(tmp_path) == BackendBlock(
            "cloud", frozenset({"workspaces"}), pinned_workspace=True
        )

    def test_invalid_json_without_backend_is_ignored(self, tmp_path: Path) -> None:
        (tmp_path / "main.tf.json").write_text("{")
        assert detect_backend(tmp_path) is None

    def test_modern_syntax_is_parsed(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "main.tf",
            """
            terraform {
              backend "gcs" {
                bucket = "b"
              }
            }
            locals {
              a = provider::aws::arn_parse("arn:aws:iam::1:role/x")
              b = [for k, v in var.m : "${k}=${v}" if v != null]
              c = <<-EOT
                hello ${var.x}
              EOT
              d = var.list[*].id
            }
            removed {
              from = aws_instance.x
              lifecycle { destroy = false }
            }
            """,
        )
        assert detect_backend(tmp_path) == _GCS

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("backend.tf", 'terraform {\n  backend "s3" {\n'),
            ("backend.tf.json", '{"terraform": {"backend": '),
        ],
    )
    def test_invalid_file_aborts(self, tmp_path: Path, name: str, content: str) -> None:
        _write(tmp_path, name, content)
        with pytest.raises(InvalidResourcesError, match=f"Cannot parse .*{name}"):
            _ = detect_backend(tmp_path)

    @pytest.mark.parametrize(
        "content",
        [
            "resource {{{",
            # Only mentions one: valid, but not supported by the parser
            "# Deploys to the cloud with this backend\nlocals {\n  \u00e9 = 1\n}\n",
            'terraform {}\nlocals {\n  \u00e9 = "backend cloud"\n}\n',
        ],
    )
    def test_files_without_backend_are_not_parsed(
        self, tmp_path: Path, content: str
    ) -> None:
        # It can't declare a backend: no reason to parse it, nor to fail on it
        _write(tmp_path, "main.tf", content)
        assert detect_backend(tmp_path) is None

    def test_through_symlinked_dependency(self, tmp_path: Path) -> None:
        shared = tmp_path / "shared.tf"
        shared.write_text('terraform {\n  backend "consul" {}\n}\n')
        group = tmp_path / "group"
        group.mkdir()
        (group / "00-backend.tf").symlink_to(shared)
        # A dangling link doesn't prevent detection
        (group / "01-missing.tf").symlink_to(tmp_path / "missing.tf")
        assert detect_backend(group) == BackendBlock("consul", shared=True)

    def test_hidden_files_are_ignored(self, tmp_path: Path) -> None:
        _write(tmp_path, ".backend.tf", 'terraform {\n  backend "gcs" {}\n}\n')
        _write(tmp_path, "backend.tf", 'terraform {\n  backend "s3" {}\n}\n')
        assert detect_backend(tmp_path) == BackendBlock("s3")

    @pytest.mark.parametrize(
        "override", ["override.tf", "backend_override.tf", "a_override.tf.json"]
    )
    def test_override_file_replaces_backend(
        self, tmp_path: Path, override: str
    ) -> None:
        # Sorted before the original one, to make sure it's applied after anyway
        _write(tmp_path, "z-backend.tf", 'terraform {\n  backend "s3" {}\n}\n')
        if override.endswith(".json"):
            content = json.dumps({"terraform": {"backend": {"local": {}}}})
        else:
            content = 'terraform {\n  backend "local" {}\n}\n'
        _write(tmp_path, override, content)
        assert detect_backend(tmp_path) == BackendBlock("local")

    @pytest.mark.parametrize("name", ["backend.tofu", "backend.tofu.json"])
    def test_tofu_files_are_read_by_opentofu_only(
        self, tmp_path: Path, name: str
    ) -> None:
        content = 'terraform { backend "gcs" { bucket = "b" } }'
        if name.endswith(".json"):
            content = '{"terraform": {"backend": {"gcs": {"bucket": "b"}}}}'
        _write(tmp_path, name, content)
        assert detect_backend(tmp_path) is None
        assert detect_backend(tmp_path, "opentofu") == _GCS

    def test_tofu_file_hides_the_tf_one_of_the_same_name(self, tmp_path: Path) -> None:
        _write(tmp_path, "backend.tf", 'terraform { backend "s3" {} }')
        _write(tmp_path, "backend.tofu", 'terraform { backend "gcs" { bucket = "b" } }')
        assert detect_backend(tmp_path) == BackendBlock("s3")
        assert detect_backend(tmp_path, "opentofu") == _GCS

    def test_tofu_override_file_replaces_backend(self, tmp_path: Path) -> None:
        _write(tmp_path, "main.tf", 'terraform { backend "s3" {} }')
        _write(
            tmp_path, "x_override.tofu", 'terraform { backend "gcs" { bucket = "b" } }'
        )
        assert detect_backend(tmp_path, "opentofu") == _GCS

    def test_override_file_without_backend_keeps_it(self, tmp_path: Path) -> None:
        _write(tmp_path, "backend.tf", 'terraform {\n  backend "s3" {}\n}\n')
        _write(tmp_path, "override.tf", 'terraform {\n  required_version = "1"\n}\n')
        assert detect_backend(tmp_path) == BackendBlock("s3")


class TestStatePlacement:
    @pytest.mark.parametrize(
        ("backend_type", "attribute"),
        [
            ("s3", "key"),
            ("azurerm", "key"),
            ("cos", "key"),
            ("oss", "key"),
            ("gcs", "prefix"),
            ("consul", "path"),
        ],
    )
    def test_path_backends(self, backend_type: str, attribute: str) -> None:
        placement = state_placement(BackendBlock(backend_type), "net/vpc")
        assert placement == StatePlacement(
            backend_config={attribute: "net/vpc"},
            location=(backend_type, frozenset({(attribute, "net/vpc")})),
        )

    def test_pg_schema_name(self) -> None:
        placement = state_placement(BackendBlock("pg"), "Net/vpc")
        name = placement.backend_config["schema_name"]
        assert name.startswith("net_vpc_")
        assert name.replace("_", "").isalnum()

    def test_kubernetes_secret_suffix(self) -> None:
        placement = state_placement(BackendBlock("kubernetes"), "net/vpc_a")
        name = placement.backend_config["secret_suffix"]
        assert name.startswith("net-vpc-a-")
        assert len(name) <= 63

    def test_names_are_kept_when_already_valid(self) -> None:
        placement = state_placement(BackendBlock("kubernetes"), "vpc")
        assert placement.backend_config == {"secret_suffix": "vpc"}

    def test_names_dont_collide(self) -> None:
        names = {
            state_placement(BackendBlock("pg"), path).backend_config["schema_name"]
            for path in ["net/vpc", "net-vpc", "net_vpc", "NET/VPC"]
        }
        assert len(names) == 4

    def test_long_names_are_truncated(self) -> None:
        long_path = "/".join(["segment"] * 20)
        first = state_placement(BackendBlock("pg"), long_path)
        second = state_placement(BackendBlock("pg"), long_path + "x")
        assert len(first.backend_config["schema_name"]) <= 63
        assert first.backend_config != second.backend_config

    def test_own_value_wins(self) -> None:
        settings = frozenset({("bucket", "b"), ("key", "state")})
        backend = BackendBlock("s3", frozenset({"bucket", "key"}), settings)
        assert state_placement(backend, "net/vpc") == StatePlacement(
            location=("s3", settings)
        )
        backend = BackendBlock("pg", frozenset({"schema_name"}))
        assert state_placement(backend, "net/vpc").backend_config == {}

    def test_shared_value_is_overridden(self) -> None:
        # Every resource group would share it otherwise
        backend = BackendBlock(
            "s3",
            frozenset({"bucket", "key"}),
            frozenset({("bucket", "b"), ("key", "state")}),
            shared=True,
        )
        placement = state_placement(backend, "net/vpc")
        assert placement == StatePlacement(
            backend_config={"key": "net/vpc"},
            location=("s3", frozenset({("bucket", "b"), ("key", "net/vpc")})),
        )
        backend = BackendBlock("pg", frozenset({"schema_name"}), shared=True)
        placement = state_placement(backend, "net/vpc")
        assert placement.backend_config["schema_name"].startswith("net_vpc_")

    @pytest.mark.parametrize(
        "backend",
        [
            None,
            BackendBlock("local"),
            BackendBlock("local", shared=True),
            BackendBlock("local", frozenset({"path"})),
            BackendBlock("cloud", shared=True),
            BackendBlock("remote", shared=True),
            BackendBlock("cloud", pinned_workspace=True),
            BackendBlock("http", frozenset({"address"})),
        ],
    )
    def test_self_placed(self, backend: BackendBlock | None) -> None:
        placement = state_placement(backend, "net/vpc")
        assert (placement.backend_config, placement.unplaced) == ({}, False)

    def test_location_identifies_the_state(self) -> None:
        def location(backend: BackendBlock, rel_path: str) -> object:
            return state_placement(backend, rel_path).location

        own = BackendBlock("s3", frozenset({"key"}), frozenset({("key", "a")}))
        derived = BackendBlock("s3")
        # A group's own key may be another group's derived one
        assert location(own, "b") == location(derived, "a")
        assert location(derived, "a") != location(derived, "b")
        http = BackendBlock(
            "http", frozenset({"address"}), frozenset({("address", "u")})
        )
        assert location(http, "a") == location(http, "b")
        for backend in [BackendBlock("local"), BackendBlock("cloud")]:
            assert location(backend, "a") is None

    @pytest.mark.parametrize(
        "backend",
        [
            BackendBlock("cloud", pinned_workspace=True, shared=True),
            BackendBlock("remote", pinned_workspace=True, shared=True),
            BackendBlock("http", frozenset({"address"}), shared=True),
            # Every resource group would write to the same file
            BackendBlock("local", frozenset({"path"}), shared=True),
            # Given through the environment, likely the same for every resource group
            BackendBlock("http"),
            BackendBlock("unknown"),
            BackendBlock("unknown", shared=True),
        ],
    )
    def test_unplaced(self, backend: BackendBlock) -> None:
        assert state_placement(backend, "net/vpc") == StatePlacement(unplaced=True)


class TestHclParserCache:
    def test_kept_under_home(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The original, not the one the session fixture points at a temp dir
        monkeypatch.setenv("HOME", tmp_path.as_posix())
        monkeypatch.setenv("USERPROFILE", tmp_path.as_posix())
        expected = tmp_path / ".terranova" / "cache" / "hcl2-parser.bin"
        assert hcl_parser_cache_file() == expected

    def test_none_without_home(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def no_home() -> Path:
            raise RuntimeError("Could not determine home directory.")

        monkeypatch.setattr(Path, "home", no_home)
        assert hcl_parser_cache_file() is None

    def test_written_where_configured(
        self, tmp_path: Path, _hcl_parser_cache_file: Path
    ) -> None:
        _write(tmp_path, "backend.tf", 'terraform {\n  backend "gcs" {}\n}\n')
        _ = detect_backend(tmp_path)
        assert Path(hcl2.parser.PARSER_FILE) == _hcl_parser_cache_file
        assert _hcl_parser_cache_file.is_file()
