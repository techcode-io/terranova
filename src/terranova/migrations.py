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
"""Migration of `manifest.yml` files to the latest manifest version.

There is one `MigrationRecipe` per minor manifest version, each one moving a
manifest from the previous version to its own. A recipe is built from a prompt:
it asks the user whatever it needs to know (see `MigrationRecipe.from_prompt`),
once per run, however many manifests it is applied to.

When a new manifest version is released, add its recipe class and register it
in `MIGRATION_RECIPES`.

`rewrite_import_sources` relies on the same round-trip machinery to follow a
resource group moved by `terranova mv`.
"""

import io
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Final, Self, cast, final, override

import click
import yaml
from marshmallow import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from terranova.exceptions import (
    InvalidManifestError,
    ManifestError,
    MissingManifestError,
    UnreadableManifestError,
    UnrewritableImportsError,
    VersionManifestError,
)
from terranova.graph import normalize_rel_path
from terranova.io import write_atomic
from terranova.schemas.manifest import LATEST_MANIFEST_VERSION, MANIFEST_SCHEMAS

ADD_ENGINE_CHANGE: Final = "add `engine` section"
"""Change reported by `MigrationTo1_4` when it adds the `engine` section."""

_SKIP: Final = "skip"
"""Engine prompt answer meaning "don't add an `engine` section"."""

_PINNED: Final = "pinned"
"""Version prompt answer meaning "ask me for an exact version"."""

_EXACT_VERSION: Final = re.compile(r"^\d+\.\d+\.\d+$")
"""Exact engine version, like `1.9.5`."""


def _is_interactive() -> bool:
    """Whether the user can be prompted (stdin is a terminal)."""
    return sys.stdin.isatty()


def _exact_version(value: str) -> str:
    """Prompt value processor accepting only an exact version."""
    if not _EXACT_VERSION.match(value):
        raise click.BadParameter("Must be an exact version like `1.9.5`.")
    return value


@dataclass(frozen=True)
class EngineChoice:
    """Values of the `engine` section added to migrated manifests."""

    name: str = "terraform"
    version: str = "system"


class MigrationRecipe:
    """
    Moves a manifest from the previous minor version, `source`, to `target`.

    The base recipe only bumps `version`, which is all it takes when the new
    version is purely additive. A recipe needing more declares it by
    overriding `needs_prompt` and `from_prompt` to collect the user's choices,
    and `migrate` to apply them.
    """

    source: ClassVar[str]
    """Manifest version the recipe applies to."""

    target: ClassVar[str]
    """Manifest version the recipe produces."""

    @classmethod
    def needs_prompt(cls, data: dict[str, Any]) -> bool:  # pyright: ignore[reportExplicitAny, reportUnusedParameter]
        """
        Whether migrating this manifest requires the user's choices.

        Args:
            data: plain parsed manifest, as found before any recipe applied.
        """
        return False

    @classmethod
    def from_prompt(cls) -> Self:
        """
        Build the recipe by asking the user what it needs.

        Without an interactive terminal, nothing is asked and the defaults
        are used. Recipes with nothing to ask use the default construction.
        """
        return cls()

    def apply(self, data: CommentedMap) -> tuple[str, ...]:
        """
        Migrate `data` in place from `source` to `target`.

        Args:
            data: round-trip parsed manifest, so comments are preserved.

        Returns:
            description of the changes besides the version bump.
        """
        data["version"] = DoubleQuotedScalarString(self.target)
        return self.migrate(data)

    def migrate(self, data: CommentedMap) -> tuple[str, ...]:  # pyright: ignore[reportUnusedParameter]
        """Change the content beyond the version bump (nothing by default)."""
        return ()


@final
class MigrationTo1_1(MigrationRecipe):
    """1.0 -> 1.1: adds `runbooks`, nothing to migrate."""

    source = "1.0"
    target = "1.1"


@final
class MigrationTo1_2(MigrationRecipe):
    """1.1 -> 1.2: adds `imports`, nothing to migrate."""

    source = "1.1"
    target = "1.2"


@final
class MigrationTo1_3(MigrationRecipe):
    """1.2 -> 1.3: adds the runbook env `if`, nothing to migrate."""

    source = "1.2"
    target = "1.3"


@final
@dataclass(frozen=True)
class MigrationTo1_4(MigrationRecipe):
    """
    1.3 -> 1.4: adds the `engine` section.

    Attributes:
        engine: section to add to manifests lacking one, `None` to add none.
    """

    source = "1.3"
    target = "1.4"

    engine: EngineChoice | None = EngineChoice()

    @classmethod
    @override
    def needs_prompt(cls, data: dict[str, Any]) -> bool:  # pyright: ignore[reportExplicitAny]
        """Only manifests without an `engine` section need to choose one."""
        return "engine" not in data

    @classmethod
    @override
    def from_prompt(cls) -> Self:
        """Ask which engine and version to add, `skip` meaning none at all."""
        if not _is_interactive():
            return cls()
        click.echo("Some manifests predate the `engine` section, choose what to add.")
        name = click.prompt(
            "Engine",
            type=click.Choice(["terraform", "opentofu", _SKIP]),
            default="terraform",
        )
        if name == _SKIP:
            return cls(engine=None)
        version = click.prompt(
            "Engine version (`system` uses the binary found in PATH)",
            type=click.Choice(["system", "latest", _PINNED]),
            default="system",
        )
        if version == _PINNED:
            version = click.prompt("Exact version", value_proc=_exact_version)
        return cls(engine=EngineChoice(name, version))

    @override
    def migrate(self, data: CommentedMap) -> tuple[str, ...]:
        """Append the chosen `engine` section, unless one is already set."""
        if "engine" in data or self.engine is None:
            return ()
        data["engine"] = CommentedMap(
            name=self.engine.name, version=self.engine.version
        )
        data.yaml_set_comment_before_after_key("engine", before="\n")  # pyright: ignore[reportUnknownMemberType]
        return (ADD_ENGINE_CHANGE,)


MIGRATION_RECIPES: Final[tuple[type[MigrationRecipe], ...]] = (
    MigrationTo1_1,
    MigrationTo1_2,
    MigrationTo1_3,
    MigrationTo1_4,
)
"""Registry of recipes, one per minor manifest version up to the latest."""


class RecipeBook:
    """
    Builds each recipe from a prompt at most once, whatever the manifest count.

    One book is used for a whole run, so the user is asked once per recipe
    and the answers apply to every manifest migrated.
    """

    def __init__(self) -> None:
        """Init an empty book."""
        self.__built: dict[type[MigrationRecipe], MigrationRecipe] = {}

    def recipe_for(
        self,
        recipe_type: type[MigrationRecipe],
        data: dict[str, Any],  # pyright: ignore[reportExplicitAny]
    ) -> MigrationRecipe:
        """
        Get the recipe to apply to a manifest.

        Args:
            recipe_type: the recipe class to apply.
            data: plain parsed manifest, as found before any recipe applied.

        Returns:
            the recipe built from the prompt when the manifest needs the
            user's choices, the default one otherwise.
        """
        if not recipe_type.needs_prompt(data):
            return recipe_type()
        if recipe_type not in self.__built:
            self.__built[recipe_type] = recipe_type.from_prompt()
        return self.__built[recipe_type]


@dataclass(frozen=True)
class MigrationOutcome:
    """Result of migrating one manifest."""

    from_version: str
    to_version: str
    changes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def migrated(self) -> bool:
        """Whether the manifest has been (or would be) rewritten."""
        return self.from_version != self.to_version

    @property
    def engine_added(self) -> bool:
        """Whether an `engine` section has been (or would be) added."""
        return ADD_ENGINE_CHANGE in self.changes


def recipes_from(version: str) -> list[type[MigrationRecipe]]:
    """
    Chain the recipes leading from `version` to the latest manifest version.

    Args:
        version: current manifest version.

    Returns:
        ordered recipe classes to apply, empty when already at the latest.

    Raises:
        VersionManifestError: no recipe leaves from `version` (or from an
            intermediate one), so the chain can't reach the latest version.
    """
    by_source = {recipe.source: recipe for recipe in MIGRATION_RECIPES}
    chain: list[type[MigrationRecipe]] = []
    while version != LATEST_MANIFEST_VERSION:
        recipe = by_source.get(version)
        if recipe is None:
            raise VersionManifestError(version)
        chain.append(recipe)
        version = recipe.target
    return chain


def _read_yaml(path: Path, keep_newlines: bool = False) -> tuple[str, dict[str, Any]]:  # pyright: ignore[reportExplicitAny]
    """
    Read a manifest as raw text and as a plain mapping carrying a `version`.

    Line endings are read as `\\n`, unless `keep_newlines` leaves them as they are.
    """
    if not path.is_file():
        raise MissingManifestError(path)
    try:
        text = path.read_text(encoding="utf-8", newline="" if keep_newlines else None)
    except (OSError, UnicodeDecodeError) as err:
        raise UnreadableManifestError(path) from err
    try:
        data = yaml.safe_load(text)  # pyright: ignore[reportAny]
    except yaml.YAMLError as err:
        raise InvalidManifestError(path) from err
    if not isinstance(data, dict) or "version" not in data:
        raise InvalidManifestError(path)
    return text, data  # pyright: ignore[reportUnknownVariableType]


def _validate(path: Path, version: str, data: dict[str, Any]) -> None:  # pyright: ignore[reportExplicitAny]
    """Validate `data` against the schema of manifest `version`."""
    schema_cls = MANIFEST_SCHEMAS.get(version)
    if schema_cls is None:
        raise VersionManifestError(version)
    try:
        schema_cls().load(data)
    except ValidationError as err:
        raise InvalidManifestError(path) from err


def _round_trip_yaml() -> YAML:
    """Build a YAML round-tripper keeping quotes and avoiding line rewrapping."""
    yml = YAML(typ="rt")
    yml.preserve_quotes = True
    yml.indent(mapping=2, sequence=4, offset=2)  # pyright: ignore[reportAny]
    yml.width = 4096
    return yml


def migrate_manifest(
    path: Path, book: RecipeBook, dry_run: bool = False
) -> MigrationOutcome:
    """
    Migrate a manifest file to the latest manifest version, in place.

    Comments, key order and quoting are preserved. The manifest is validated
    against its current schema before, and against the latest schema after,
    the rewrite. Nothing is written unless both checks pass.

    Args:
        path: the `manifest.yml` file.
        book: builds the recipes, prompting the user when one needs it.
        dry_run: compute the outcome without writing.

    Returns:
        what happened, `migrated` being false when already up to date.

    Raises:
        ManifestError: the manifest can't be read, is invalid or has an
            unsupported version. The file is left untouched.
    """
    text, plain = _read_yaml(path)
    version = str(plain["version"])  # pyright: ignore[reportAny]
    _validate(path, version, plain)
    chain = recipes_from(version)
    if not chain:
        return MigrationOutcome(version, version)

    yml = _round_trip_yaml()
    data: CommentedMap = yml.load(text)  # pyright: ignore[reportAny, reportUnknownMemberType]
    changes: list[str] = []
    for recipe_type in chain:
        changes.extend(book.recipe_for(recipe_type, plain).apply(data))

    out = io.StringIO()
    yml.dump(data, out)  # pyright: ignore[reportUnknownMemberType]
    new_text = out.getvalue()
    _validate(path, LATEST_MANIFEST_VERSION, yaml.safe_load(new_text))  # pyright: ignore[reportAny]

    if not dry_run:
        write_atomic(path, new_text)
    return MigrationOutcome(version, LATEST_MANIFEST_VERSION, tuple(changes))


def _import_source(entry: object) -> str | None:
    """Normalized `from` of an `imports` entry, `None` when it has none."""
    if not isinstance(entry, dict):
        return None
    value = cast("dict[str, object]", entry).get("from")
    return normalize_rel_path(value) if isinstance(value, str) else None


_SAFE_PLAIN = re.compile(r"[A-Za-z0-9_./-]+")
"""A value safe to write unquoted, in block or flow context."""


def _scalar_end(line: str, column: int, flow: bool) -> int | None:
    """
    End of the scalar starting at `column` of `line`, `None` if it goes on.

    A plain scalar ends at a comment (` #`) or the end of the line, or at `,`,
    `]` and `}` too in a `flow` collection.
    """
    quote = line[column]
    i = column + 1
    if quote not in "\"'":
        stops = "\r\n,]}" if flow else "\r\n"
        while i < len(line) and line[i] not in stops:
            if line[i] == "#" and line[i - 1] in " \t":
                break
            i += 1
        return column + len(line[column:i].rstrip())
    while i < len(line):
        if (quote == '"' and line[i] == "\\") or (
            quote == "'" and line.startswith("''", i)
        ):
            i += 2
        elif line[i] == quote:
            return i + 1
        else:
            i += 1
    return None


def _replacement(quote: str, value: str) -> str:
    """`value` as a YAML scalar, in the quoting style of the one it replaces."""
    if quote == "'":
        return "'" + value.replace("'", "''") + "'"
    if quote != '"' and _SAFE_PLAIN.fullmatch(value):
        # Unquoted, unless it would read as something else (a number, `yes`...)
        try:
            if cast("object", yaml.safe_load(value)) == value:
                return value
        except yaml.YAMLError:
            pass
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _rewritten_imports(
    path: Path,
    text: str,
    version: str,
    plain: dict[str, Any],  # pyright: ignore[reportExplicitAny]
    source: str,
    destination: str,
) -> tuple[str, int]:
    """
    The manifest `text` with its `imports[].from: <source>` at `destination`.

    Only the `from` scalars are replaced, right in the text: dumping the
    document again would reformat it (indentation, line breaks...).

    Returns:
        the new text and the number of entries rewritten.

    Raises:
        ManifestError: the manifest is invalid, or the rewrite didn't give the
            expected imports.
    """
    _validate(path, version, plain)
    yml = _round_trip_yaml()
    try:
        data: CommentedMap = yml.load(text)  # pyright: ignore[reportAny, reportUnknownMemberType]
    except YAMLError as err:
        # Stricter than PyYAML, e.g. on duplicate keys
        raise InvalidManifestError(path) from err

    # Line breaks as YAML counts them: `splitlines` would also split on U+2028...
    # As YAML breaks lines (`\r\n`, `\n`, `\r`): `splitlines` would also
    # split on U+2028... A line mismatch still can't go unnoticed: the result
    # is checked below.
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", text)
    positions: list[tuple[int, int, bool]] = []
    for entry in cast("list[object]", data["imports"]):
        if isinstance(entry, CommentedMap) and _import_source(entry) == source:
            if "from" not in entry.lc.data:  # pyright: ignore[reportUnknownMemberType]
                # Merged in (`<<: *anchor`): rewriting the anchor would change
                # every entry using it
                raise InvalidManifestError(path)
            line, column = cast("tuple[int, int]", entry.lc.value("from"))  # pyright: ignore[reportUnknownMemberType]
            flow = bool(entry.fa.flow_style())  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            positions.append((line, column, flow))
    for line, column, flow in sorted(positions, reverse=True):
        if line >= len(lines) or column >= len(lines[line]):
            raise InvalidManifestError(path)
        end = _scalar_end(lines[line], column, flow)
        if end is None:
            # A quoted scalar spanning several lines: not worth supporting
            raise InvalidManifestError(path)
        scalar = _replacement(lines[line][column], destination)
        lines[line] = lines[line][:column] + scalar + lines[line][end:]
    new_text = "".join(lines)

    # The very imports expected, each pointing where it did but at `source`
    try:
        new_plain = yaml.safe_load(new_text)  # pyright: ignore[reportAny]
    except yaml.YAMLError as err:
        raise InvalidManifestError(path) from err
    if not isinstance(new_plain, dict):
        raise InvalidManifestError(path)
    _validate(path, version, new_plain)  # pyright: ignore[reportUnknownArgumentType]
    expected = [
        destination if current == source else current
        for current in map(_import_source, cast("list[object]", plain["imports"]))
    ]
    actual = list(
        map(_import_source, cast("list[object]", new_plain.get("imports") or []))  # pyright: ignore[reportUnknownMemberType]
    )
    if actual != expected:
        raise InvalidManifestError(path)
    return new_text, len(positions)


def rewrite_import_sources(
    path: Path, source: str, destination: str, dry_run: bool = False
) -> int:
    """
    Point every `imports[].from` of a manifest that targets `source` at `destination`.

    Comments, key order and quoting are preserved. The manifest is validated
    against its schema before and after the rewrite, and nothing is written
    unless both checks pass or when nothing has to change.

    Args:
        path: the `manifest.yml` file.
        source: resource group path the imports currently point at, relative
            to the resources directory.
        destination: resource group path to point them at instead.
        dry_run: count the entries to rewrite without writing.

    Returns:
        the number of `imports` entries rewritten (or to rewrite).

    Raises:
        ManifestError: the manifest can't be read, is invalid or has an
            unsupported version. The file is left untouched.
    """
    # Line endings are kept, to write them back unchanged
    text, plain = _read_yaml(path, keep_newlines=True)
    version = str(plain["version"])  # pyright: ignore[reportAny]
    imports = cast("object", plain.get("imports"))
    if not isinstance(imports, list):
        return 0
    source = normalize_rel_path(source)
    if not any(
        _import_source(entry) == source for entry in cast("list[object]", imports)
    ):
        return 0
    try:
        new_text, rewritten = _rewritten_imports(
            path, text, version, plain, source, normalize_rel_path(destination)
        )
    except ManifestError as err:
        # It does import from `source`: leaving it so would break it
        raise UnrewritableImportsError(path, source) from err

    if not dry_run:
        write_atomic(path, new_text, newline="")
    return rewritten
