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
Give each resource group its own state, whatever the backend it's configured with.

Resource groups usually share one backend (a bucket, a database...), so each one has to
store its state at a distinct location derived from its path in the conf layout. Every
backend names that location differently, and some don't accept it on the command line
at all, so the backend is detected from the group's configuration files first.
"""

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from re import Pattern
from typing import Final, cast

from terranova.exceptions import InvalidResourcesError

# Pseudo backend type for a `cloud {}` block (HCP Terraform / Terraform Enterprise)
CLOUD_BACKEND: Final[str] = "cloud"

# What a file declaring a backend contains, in native or JSON syntax: only such files
# are parsed, so a file merely mentioning one never fails `init`
_DECLARES_TERRAFORM_RE: Final[Pattern[str]] = re.compile(r'(^|[\s{"])terraform\b')
_DECLARES_BACKEND_RE: Final[Pattern[str]] = re.compile(
    r'\bbackend\s+"[^"\n]*"\s*\{|\bcloud\s*\{|"(backend|cloud)"\s*:'
)


# A parsed configuration file, in Terraform's JSON syntax structure
type JsonValue = (
    dict[str, JsonValue] | list[JsonValue] | str | int | float | bool | None
)

# Where a state ends up: the backend type and its settings, location included
type StateLocation = tuple[str, frozenset[tuple[str, str]]]


@dataclass(frozen=True)
class BackendBlock:
    """The state backend a resource group is configured with."""

    type: str
    # Attributes set directly in the block (nested blocks included by name)
    attributes: frozenset[str] = field(default_factory=frozenset)
    # Values of the scalar attributes, as strings
    settings: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    # Whether `workspaces { name = ... }` pins a single workspace (`cloud`/`remote`)
    pinned_workspace: bool = False
    # Whether it's declared in a file linked from `shared`, so other groups may use it
    shared: bool = False


@dataclass(frozen=True)
class StatePlacement:
    """How to place a resource group's state into its backend."""

    # Passed as `-backend-config=<key>=<value>` to `terraform init`
    backend_config: dict[str, str] = field(default_factory=dict)
    # Set when the location can't be derived: groups sharing the backend may collide
    unplaced: bool = False
    # Where the state ends up, when known: two groups with the same one collide
    location: StateLocation | None = None


@dataclass(frozen=True)
class _Name:
    """Constraints of a backend-specific name for a resource group."""

    invalid_chars: Pattern[str]
    separator: str
    max_length: int
    lowercase: bool = False

    def derive(self, rel_path: str) -> str:
        """
        Derive a name from `rel_path`, distinct for every distinct `rel_path`.

        When the path can't be used as-is, a short digest of the original path is
        appended, so `net/vpc` and `net-vpc` never end up sharing a name.
        """
        name = rel_path.lower() if self.lowercase else rel_path
        name = self.invalid_chars.sub(self.separator, name).strip(self.separator)
        if name == rel_path and len(name) <= self.max_length:
            return name
        digest = hashlib.sha256(rel_path.encode("utf-8")).hexdigest()[:8]
        prefix = name[: self.max_length - len(digest) - 1].strip(self.separator)
        return f"{prefix}{self.separator}{digest}" if prefix else digest


# `pg` quotes the schema name, lowercase keeps it usable without quoting
_PG_SCHEMA: Final[_Name] = _Name(re.compile(r"[^a-z0-9_]+"), "_", 63, lowercase=True)
# Used in the secret name and as a label value: a DNS label
_K8S_SUFFIX: Final[_Name] = _Name(re.compile(r"[^a-z0-9-]+"), "-", 63, lowercase=True)

# Backend type -> attribute holding a free-form path to the state
_PATH_ATTRIBUTES: Final[dict[str, str]] = {
    "azurerm": "key",
    "consul": "path",
    "cos": "key",
    "gcs": "prefix",
    "oss": "key",
    "s3": "key",
}
# Backend type -> (attribute, constraints) for a name derived from the path
_NAME_ATTRIBUTES: Final[dict[str, tuple[str, _Name]]] = {
    "kubernetes": ("secret_suffix", _K8S_SUFFIX),
    "pg": ("schema_name", _PG_SCHEMA),
}
# Backends whose workspace mapping (`name`/`tags`/`prefix`, or `TF_WORKSPACE`) selects
# the state. It can't be derived: `TF_WORKSPACE` must name an existing workspace.
_WORKSPACE_BACKENDS: Final[frozenset[str]] = frozenset({CLOUD_BACKEND, "remote"})


def location_attribute(backend_type: str) -> str | None:
    """The setting deriving a state location in this backend, if there's one."""
    if backend_type in _NAME_ATTRIBUTES:
        return _NAME_ATTRIBUTES[backend_type][0]
    return _PATH_ATTRIBUTES.get(backend_type)


def state_placement(backend: BackendBlock | None, rel_path: str) -> StatePlacement:
    """
    Compute where the state of the resource group at `rel_path` goes in `backend`.

    A location set in the resource group's own backend block takes precedence over the
    derived one. One set in a shared block doesn't: every resource group would use it.
    """
    if backend is None:
        return StatePlacement()
    if backend.type == "local":
        # The state lives next to each resource group, unless a shared block moves it
        return StatePlacement(unplaced=backend.shared and "path" in backend.attributes)

    if backend.type in _WORKSPACE_BACKENDS:
        # A single workspace pinned in a shared block is used by every resource group
        return StatePlacement(unplaced=backend.shared and backend.pinned_workspace)

    if backend.type in _PATH_ATTRIBUTES:
        attribute, value = _PATH_ATTRIBUTES[backend.type], rel_path
    elif backend.type in _NAME_ATTRIBUTES:
        attribute, name = _NAME_ATTRIBUTES[backend.type]
        value = name.derive(rel_path)
    elif backend.type == "http":
        # Its address is a whole URL: only the user can give one per resource group
        if backend.shared or "address" not in backend.attributes:
            return StatePlacement(unplaced=True)
        return StatePlacement(location=(backend.type, backend.settings))
    else:
        return StatePlacement(unplaced=True)

    if attribute in backend.attributes and not backend.shared:
        return StatePlacement(location=(backend.type, backend.settings))
    settings = {(key, val) for key, val in backend.settings if key != attribute}
    return StatePlacement(
        backend_config={attribute: value},
        location=(backend.type, frozenset({*settings, (attribute, value)})),
    )


def detect_backend(
    work_dir: Path, engine_name: str = "terraform"
) -> BackendBlock | None:
    """
    Detect the backend configured by the `.tf`/`.tf.json` files of `work_dir`.

    Files are considered as the engine does: hidden ones are ignored, and a backend
    declared in an override file replaces the original one entirely. `opentofu` also
    reads `.tofu`/`.tofu.json` files, each hiding the `.tf` one of the same name.

    Raises:
        InvalidResourcesError: if a file that may declare the backend can't be parsed,
            since its state location can't be derived without it.
    """
    files = [
        file
        for file in sorted([*work_dir.glob("*.tf"), *work_dir.glob("*.tf.json")])
        if engine_name != "opentofu" or not _tofu_counterpart(file).exists()
    ]
    if engine_name == "opentofu":
        files += sorted([*work_dir.glob("*.tofu"), *work_dir.glob("*.tofu.json")])
    # `pathlib` matches hidden files, terraform ignores them
    files = [file for file in files if not file.name.startswith(".")]
    backend = next(
        (
            found
            for file in files
            if not _is_override(file)
            if (found := _detect_in_file(file))
        ),
        None,
    )
    for file in files:
        if _is_override(file):
            backend = _detect_in_file(file) or backend
    return backend


def _tofu_counterpart(file: Path) -> Path:
    """The file `opentofu` reads instead of a `.tf`/`.tf.json` one, if it exists."""
    return file.with_name(re.sub(r"\.tf(\.json)?$", r".tofu\1", file.name))


def _is_override(file: Path) -> bool:
    """Whether `file` is an override file (`override.tf`, `*_override.tf`...)."""
    stem = file.name.removesuffix(".json").removesuffix(".tf").removesuffix(".tofu")
    return stem == "override" or stem.endswith("_override")


def _detect_in_file(file: Path) -> BackendBlock | None:
    """Detect the backend declared in `file`, if any."""
    try:
        content = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # e.g. a dangling dependency link: terraform reports it better
        return None
    # Only parse the files that may declare it: parsing is the costly part
    if not (
        _DECLARES_TERRAFORM_RE.search(content) and _DECLARES_BACKEND_RE.search(content)
    ):
        return None
    try:
        document = _parse(file, content)
    except ValueError as err:
        raise InvalidResourcesError(
            cause=f"Cannot parse {file.as_posix()} to detect its backend: {err}",
            resolution=(
                "Fix the file, or run `terraform validate` in the resource group "
                "to see the error"
            ),
        ) from err
    # Dependencies from `shared` are symbolic links
    return _find_backend(document, shared=file.is_symlink())


def hcl_parser_cache_file() -> Path | None:
    """
    Where the HCL grammar is cached once compiled, which takes about a second.

    By default, it's next to `hcl2`'s modules: read-only once packaged (e.g. under
    `/opt`), and keyed by its absolute path, so a prebuilt one can't be shipped either.
    `None` when there is no home directory to cache it in.
    """
    try:
        return Path.home() / ".terranova" / "cache" / "hcl2-parser.bin"
    except RuntimeError:
        return None


def _parse(file: Path, content: str) -> JsonValue:
    """
    Parse a configuration file into the JSON syntax structure.

    Native syntax is turned into the same structure as the JSON one, e.g.
    `{"terraform": [{"backend": [{"s3": {"bucket": "b"}}]}]}`.

    Raises:
        ValueError: if the file isn't valid.
    """
    if file.name.endswith(".json"):
        return cast(JsonValue, json.loads(content))

    # Imported lazily: it takes a while, and only `init` needs it
    # `loads` returns an untyped `dict`
    from hcl2 import (
        loads,  # pyright: ignore[reportUnknownVariableType]
        parser,
    )
    from hcl2.utils import SerializationOptions
    from lark.exceptions import LarkError

    # Must be set before the parser is first built (it's then kept in memory)
    # Without one, it's only slower: the grammar is compiled at each run
    cache_file = hcl_parser_cache_file()
    if cache_file:
        parser.PARSER_FILE = cache_file
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    options = SerializationOptions(
        with_comments=False, explicit_blocks=False, strip_string_quotes=True
    )
    try:
        return cast(
            JsonValue,
            loads(content, serialization_options=options),
        )
    except (LarkError, RuntimeError) as err:
        raise ValueError(str(err)) from err


def _find_backend(document: JsonValue, shared: bool) -> BackendBlock | None:
    """Find the `backend`/`cloud` block of a parsed configuration file."""
    for root in _objects(document):
        for terraform in _objects(root.get("terraform")):
            for backends in _objects(terraform.get("backend")):
                for backend_type, config in backends.items():
                    return _block(backend_type, config, shared)
            if CLOUD_BACKEND in terraform:
                return _block(CLOUD_BACKEND, terraform[CLOUD_BACKEND], shared)
    return None


def _block(backend_type: str, config: JsonValue, shared: bool) -> BackendBlock:
    """Build a `BackendBlock` out of a parsed `backend`/`cloud` block."""
    attributes: set[str] = set()
    settings: set[tuple[str, str]] = set()
    pinned_workspace = False
    for item in _objects(config):
        attributes.update(item.keys())
        settings.update(
            (key, str(value))
            for key, value in item.items()
            if isinstance(value, str | int | float | bool)
        )
        for workspaces in _objects(item.get("workspaces")):
            pinned_workspace = pinned_workspace or "name" in workspaces
    return BackendBlock(
        backend_type,
        frozenset(attributes),
        frozenset(settings),
        pinned_workspace=pinned_workspace,
        shared=shared,
    )


def _objects(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    """Iterate over the objects of a block, given as an object or a list of them."""
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            yield item
