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
`terranova mv`: move a resource group and migrate its backend state.

The state location of a group in its backend (the `key` in `s3`, the `prefix` in
`gcs`...) is derived from its path relative to the resources directory (see
`terranova init`), so moving the files alone would point the group at a new, empty
state. The move runs in steps:

1. pre-flight checks on both paths, then `plan` must report no changes;
2. the files move (`git mv` when tracked, a plain rename otherwise), and every
   `imports[].from` pointing at the old path is rewritten;
3. a trial: `init` at the new path with the old state location, then `plan` must still
   report no changes. Terraform resolves every path itself, so a broken one
   (`file("../x")`, a module `source`...) fails it: everything is put back;
4. `init -migrate-state` with the new location copies the state, in every workspace;
5. `plan` at the new location must still report no changes.

When the location doesn't depend on the path (set in the backend block, selected by a
workspace, or a local state moving with the files), the trial is the final setup:
steps 4 and 5 are skipped.

A failure after step 3 prints the commands restoring the previous layout.
The state at the old location is never deleted.
"""

import json
import os
import re
import shlex
import shutil
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import cast

import click
import yaml
from click.exceptions import Exit
from proclet import ErrorReturnCode

from terranova.backends import (
    StatePlacement,
    detect_backend,
    location_attribute,
    state_placement,
)
from terranova.binds import Git, Terraform, TerraformChangeError
from terranova.commands.helpers import (
    complete_resource_path,
    find_all_resource_dirs,
    mount_context,
)
from terranova.commands.init import init_resource_group
from terranova.exceptions import (
    BackendKeyMismatchError,
    BrokenAtDestinationError,
    BrokenLinkError,
    DestinationExistsError,
    DestinationStateExistsError,
    ExternalReferenceError,
    IncompleteMoveError,
    InvalidMovePathError,
    InvalidResourcesError,
    ManifestError,
    MoveError,
    NestedResourceGroupError,
    NotAResourceGroupError,
    PendingChangesError,
    RelativeReferenceError,
    UninitializedGroupError,
    UnknownBackendError,
    UnrewritableImportsError,
)
from terranova.graph import normalize_rel_path
from terranova.migrations import rewrite_import_sources
from terranova.resources import ResourcesManifest
from terranova.utils import AppContext, Constants, log

_TERRAFORM_DATA_DIR = ".terraform"

_RUNBOOKS_DIR = "runbooks"
"""The directory of a group its runbooks run in (see `terranova runbook`)."""

_PATH_PREFIX = re.compile(r"""(?<![^\s"'`=,(\[])\$\{[^{}\n]*\}/""")
"""An interpolation starting a path (`${path.module}/`...): what follows is relative."""

_QUOTED = re.compile(r'"([^"\n]*)"')
"""A quoted string, which may be a path with spaces or commas."""

_PATH_TOKEN = re.compile(r"[^\s\"'`=,(){}\[\]]+")
"""A word that may be a path, e.g. `../x` out of `file("../x")` or `--f=../x`."""

_TERRAFORM_SUFFIXES = (
    ".tf",
    ".tf.json",
    ".tofu",
    ".tofu.json",
    ".tfvars",
    ".tfvars.json",
)


@dataclass(frozen=True)
class _Importer:
    """A manifest with `imports` entries pointing at the moved group."""

    rel_path: str
    """Resource group of the manifest, after the move."""

    manifest: Path
    """The `manifest.yml` file, after the move."""

    entries: int
    """Number of `imports` entries to rewrite."""


@dataclass(frozen=True)
class _Move:
    """Everything a move needs, computed before anything changes."""

    source: str
    destination: str
    source_dir: Path
    destination_dir: Path
    use_git: bool
    source_placement: StatePlacement = field(default_factory=StatePlacement)
    destination_placement: StatePlacement = field(default_factory=StatePlacement)
    has_runbooks: bool = False
    importers: tuple[_Importer, ...] = ()

    @property
    def relocates_state(self) -> bool:
        """Whether the state location is derived from the path, so changes with it."""
        return bool(self.destination_placement.backend_config)


@dataclass
class _Progress:
    """What a move has changed so far, to tell the user how to restore it."""

    moved: bool = False
    copied: bool = False
    """Whether the state may be at both locations (never with a local backend)."""
    created: list[Path] = field(default_factory=list)
    """The parent directories created for the destination, deepest first."""

    links: dict[str, tuple[str, bool]] = field(default_factory=dict)
    """The links at the top of the group (target, whether it's a directory):
    `init` removes the ones that aren't dependencies."""

    rewritten: list[Path] = field(default_factory=list)
    originals: dict[Path, bytes] = field(default_factory=dict)
    """The content of each rewritten manifest, before the move."""


def _location(placement: StatePlacement) -> str:
    """A derived state location for messages, e.g. "key `team/app`"."""
    return ", ".join(
        f"{attribute} `{value}`"
        for attribute, value in placement.backend_config.items()
    )


def _rel_path(raw: str) -> str:
    """Normalize a user-given path relative to the resources directory."""
    if PurePosixPath(raw).is_absolute() or PureWindowsPath(raw).anchor:
        raise InvalidMovePathError(raw, "is absolute")
    rel_path = normalize_rel_path(raw)
    if rel_path == "." or rel_path == ".." or rel_path.startswith("../"):
        raise InvalidMovePathError(raw, "isn't inside the resources directory")
    return rel_path


def _is_inside(rel_path: str, parent: str) -> bool:
    """Whether `rel_path` is `parent` itself or below it."""
    return rel_path == parent or rel_path.startswith(f"{parent}/")


def _is_git_tracked(resources_dir: Path, source: str) -> bool:
    """Whether the source group is tracked by a git repository, to keep its history."""
    if shutil.which("git") is None:
        return False
    git = Git(resources_dir)
    try:
        return git.is_tracked(Path(source))
    except ErrorReturnCode:
        # Not a git repository
        return False


def _in_data_dir(directory: Path, resources_dir: Path) -> bool:
    """Whether `directory` lies in the terraform data dir of a directory above it."""
    target = os.path.normpath(directory.absolute())
    top = os.path.normpath(resources_dir.absolute())
    parent = os.path.dirname(target)
    while parent == top or parent.startswith(top + os.sep):
        if os.path.basename(parent) == _TERRAFORM_DATA_DIR:
            return True
        data_dir = os.path.normpath(_data_dir(Path(parent)).absolute())
        if target.startswith(data_dir + os.sep):
            return True
        if parent == top:
            break
        parent = os.path.dirname(parent)
    return False


def _walk(group_dir: Path) -> Generator[tuple[Path, list[str], list[str]]]:
    """
    Walk a group as `os.walk` does, linked directories included but not the
    data dir.

    Each directory is only walked once, so a link back to an ancestor can't make
    the walk loop, but every link to one is listed.
    """
    # Downloaded modules aren't the group's: skip its data dir too
    seen: set[str] = {os.path.realpath(_data_dir(group_dir))}
    for root, dirs, names in os.walk(group_dir, followlinks=True):
        seen.add(os.path.realpath(root))
        yield Path(root), list(dirs), sorted(names)
        dirs[:] = [
            name
            for name in dirs
            if name != _TERRAFORM_DATA_DIR
            and os.path.realpath(os.path.join(root, name)) not in seen
        ]


def _terraform_files(group_dir: Path) -> Generator[tuple[Path, str]]:
    """
    The terraform files of a group, with their content.

    Dependency links (files, and the files of linked directories) are included
    as terraform reads them: from where they are linked.
    """
    for root, _, names in _walk(group_dir):
        for name in names:
            if not name.endswith(_TERRAFORM_SUFFIXES):
                continue
            path = root / name
            try:
                yield path, path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue


def _is_absolute(path: str) -> bool:
    """Whether a `/`-separated path is absolute."""
    # On Windows, `isabs` says no without a drive, e.g. for `/x`
    return path.startswith("/") or os.path.isabs(path)


def _relative_paths(text: str, whole: bool = False) -> list[str]:
    """
    The words and the quoted strings of `text` that look like relative paths
    with a `..` segment, and `text` itself when it's one value (`whole`).

    A deliberately simple scan, for what terraform can't check itself: paths in
    runbooks, and in other groups. Words in comments count too, and a path
    computed otherwise than by a leading `${...}/` can be missed.
    """
    text = _PATH_PREFIX.sub("", text)
    strings = [text] if whole else cast("list[str]", _QUOTED.findall(text))
    words = cast("list[str]", _PATH_TOKEN.findall(text))
    paths = (word.replace("\\", "/") for word in [*words, *strings])
    return [
        path for path in paths if ".." in path.split("/") and not _is_absolute(path)
    ]


def _steps(start_dir: Path, rel_path: str) -> list[str]:
    """Every directory, normalized, that `rel_path` goes through from `start_dir`."""
    current = os.path.normpath(start_dir.absolute())
    steps: list[str] = []
    for segment in rel_path.split("/"):
        current = os.path.normpath(os.path.join(current, segment))
        steps.append(current)
    return steps


def _is_within(path: str, directory: Path) -> bool:
    """Whether the normalized `path` is `directory` or below it."""
    root = os.path.normpath(directory.absolute())
    return path == root or path.startswith(root + os.sep)


def _manifest_entries(group_dir: Path, name: str) -> list[dict[str, object]]:
    """The entries of a list of the group's manifest, none if it can't be read."""
    try:
        manifest = cast(
            "object",
            yaml.safe_load(
                (group_dir / Constants.MANIFEST_FILE_NAME).read_text(encoding="utf-8")
            ),
        )
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return []
    if not isinstance(manifest, dict):
        return []
    entries = cast("dict[str, object]", manifest).get(name)
    return [
        cast("dict[str, object]", entry)
        for entry in (
            cast("list[object]", entries) if isinstance(entries, list) else []
        )
        if isinstance(entry, dict)
    ]


def _depends_on(group_dir: Path, shared_dir: Path, source_dir: Path) -> bool:
    """Whether a dependency of the group is a file of `source_dir`, links resolved."""
    real_source_dir = Path(os.path.realpath(source_dir))
    return any(
        # `init` links to the normalized path, relative to the shared dir
        _is_within(
            os.path.realpath(os.path.normpath(shared_dir.absolute() / path)),
            real_source_dir,
        )
        for dependency in _manifest_entries(group_dir, "dependencies")
        if isinstance(path := dependency.get("source"), str)
    )


def _leads_into(path: Path, real_source_dir: Path) -> bool:
    """Whether `path` is a symbolic link leading inside a directory, or through it."""
    # One leading nowhere already isn't broken by the move
    if not path.is_symlink() or not path.exists():
        return False
    if _is_within(os.path.realpath(path), real_source_dir):
        return True
    target = os.readlink(path).replace("\\", "/")
    return not _is_absolute(target) and any(
        _is_within(step, real_source_dir)
        for step in _steps(Path(os.path.realpath(path.parent)), target)
    )


def _links_into(group_dir: Path, source_dir: Path) -> list[Path]:
    """The symbolic links of the group leading inside `source_dir`, or through it."""
    real_source_dir = Path(os.path.realpath(source_dir))
    links: list[Path] = []
    for root, dirs, names in _walk(group_dir):
        if _is_within(os.path.realpath(root), real_source_dir):
            # Reached through a link: those of the source move along with it
            continue
        links += [
            root / name
            for name in [*dirs, *names]
            if _leads_into(root / name, real_source_dir)
        ]
    return links


def _files_outside_groups(
    top: Path, group_dirs: set[Path]
) -> Generator[tuple[Path, str | None]]:
    """
    The files and links below `top` out of any group, e.g. local modules, with
    the content of the terraform ones.
    """
    for root, dirs, names in os.walk(top):
        links = [name for name in dirs if (Path(root) / name).is_symlink()]
        dirs[:] = [
            name
            for name in dirs
            if name != _TERRAFORM_DATA_DIR and Path(root) / name not in group_dirs
        ]
        for name in [*links, *names]:
            path = Path(root) / name
            text: str | None = None
            if name.endswith(_TERRAFORM_SUFFIXES):
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    pass
            yield path, text


def _runbook_paths(group_dir: Path) -> list[tuple[str, str]]:
    """
    The relative paths with `..` in the runbooks of a group.

    Returns:
        each path, after the directory it's relative to, itself relative to the
        group: `runbooks` for a `workdir`, `runbooks/<workdir>` (where the
        runbook runs) for the `entrypoint`, the `args` and the `env`.
    """
    found: list[tuple[str, str]] = []
    for fields in _manifest_entries(group_dir, "runbooks"):
        workdir = fields.get("workdir")
        run_dir = _RUNBOOKS_DIR
        if isinstance(workdir, str):
            found += [
                (_RUNBOOKS_DIR, path) for path in _relative_paths(workdir, whole=True)
            ]
            run_dir = os.path.join(_RUNBOOKS_DIR, workdir)
        values: list[object] = [fields.get("entrypoint")]
        for name in ("args", "env"):
            items = fields.get(name)
            for item in cast("list[object]", items) if isinstance(items, list) else []:
                if isinstance(item, dict):
                    values += cast("dict[str, object]", item).values()
                else:
                    values.append(item)
        found += [
            (run_dir, path)
            for value in values
            if isinstance(value, str)
            for path in _relative_paths(value, whole=True)
        ]
    return found


def _breaks(source_root: str, destination_root: str, real_dir: str, path: str) -> bool:
    """
    Whether the move breaks a relative path of the group used from `real_dir`.

    It must lead to the same place from the destination, or to its moved
    counterpart when it stays in the group. So must each step in the group: one
    spelling the name of the group (`../../<name>/x`) breaks when it's renamed.
    """
    # A directory out of the group (reached by a link) doesn't move
    moved_dir = (
        destination_root + real_dir[len(source_root) :]
        if _is_within(real_dir, Path(source_root))
        else real_dir
    )
    before = _steps(Path(real_dir), path)
    after = _steps(Path(moved_dir), path)
    for index, (old, new) in enumerate(zip(before, after, strict=True)):
        if _is_within(old, Path(source_root)):
            if new != destination_root + old[len(source_root) :]:
                return True
        elif index == len(before) - 1 and new != old:
            return True
    return False


def _broken_links(
    source_dir: Path, destination_dir: Path, targets: set[str]
) -> list[str]:
    """
    The symbolic links of the group the move breaks, relative to it.

    Not those `init` handles: the dependencies (`targets`), which it links again,
    and the ones at the top of the group, which it removes otherwise.
    """
    source_root = os.path.realpath(source_dir)
    destination_root = os.path.realpath(destination_dir)
    data_dir = os.path.realpath(_data_dir(source_dir))
    broken: list[str] = []
    for root, dirs, names in os.walk(source_dir):
        entries = [*dirs, *names]
        dirs[:] = [
            name
            for name in dirs
            if name != _TERRAFORM_DATA_DIR
            and os.path.realpath(os.path.join(root, name)) != data_dir
        ]
        if Path(root) == source_dir:
            continue
        for name in entries:
            link = Path(root) / name
            rel_path = link.relative_to(source_dir).as_posix()
            if not link.is_symlink() or not link.exists() or rel_path in targets:
                continue
            target = os.readlink(link).replace("\\", "/")
            if (
                _is_within(os.path.realpath(link), Path(source_root))
                if _is_absolute(target)
                else _breaks(
                    source_root, destination_root, os.path.realpath(root), target
                )
            ):
                broken.append(rel_path)
    return sorted(broken)


def _breaks_runbooks(source_dir: Path, destination_dir: Path) -> bool:
    """
    Whether a `..` path of the group's runbooks is broken by the move.

    Terraform never sees them: they're checked here.
    """
    source_root = os.path.realpath(source_dir)
    destination_root = os.path.realpath(destination_dir)
    return any(
        # The system resolves `..` from the real directory
        _breaks(
            source_root, destination_root, os.path.realpath(source_dir / run_dir), path
        )
        for run_dir, path in _runbook_paths(source_dir)
    )


def _external_references(
    resources_dir: Path,
    shared_dir: Path,
    all_dirs: list[tuple[Path, str]],
    source: str,
) -> list[str]:
    """
    The files out of the source (terraform, manifests, links) with paths going
    through it, which the trial at the new location can't see: those of other
    groups, and those out of any group which they may use (local modules, shared
    files).

    Not only ending in it: `a/..` doesn't resolve either once `a` moved. Those
    of terraform files are tried from the file's directory and from the
    group's, either being possible.
    """
    source_dir = resources_dir / source

    real_source_dir = Path(os.path.realpath(source_dir))

    def reaches(target: Path, base: Path, path: str) -> bool:
        return any(_is_within(step, target) for step in _steps(base, path))

    files: set[str] = set()
    for full_path, rel_path in all_dirs:
        if rel_path == source:
            continue
        files.update(
            f"{rel_path}/{path.relative_to(full_path).as_posix()}"
            for path in _links_into(full_path, source_dir)
        )
        for path, text in _terraform_files(full_path):
            if any(
                reaches(source_dir, base, reference)
                for reference in _relative_paths(text)
                for base in (path.parent, full_path)
            ):
                files.add(f"{rel_path}/{path.relative_to(full_path).as_posix()}")
        if _depends_on(full_path, shared_dir, source_dir) or any(
            # Runbooks resolve `..` from the real directory they run in
            reaches(
                real_source_dir,
                Path(os.path.realpath(full_path / run_dir)),
                reference,
            )
            for run_dir, reference in _runbook_paths(full_path)
        ):
            files.add(f"{rel_path}/{Constants.MANIFEST_FILE_NAME}")

    group_dirs = {full_path for full_path, _ in all_dirs}
    for top in (resources_dir, shared_dir):
        for path, text in _files_outside_groups(top, group_dirs):
            if _leads_into(path, real_source_dir) or any(
                reaches(source_dir, path.parent, reference)
                for reference in _relative_paths(text or "")
            ):
                files.add(Path(os.path.relpath(path, resources_dir)).as_posix())
    return sorted(files)


def _resolves_inside(path: Path, resources_dir: Path) -> bool:
    """
    Whether `path`, links resolved, is inside the resources directory.

    Only its closest existing ancestor is resolved when it doesn't exist yet.
    """
    existing = path
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    top = os.path.realpath(resources_dir)
    real = os.path.realpath(existing)
    return real == top or real.startswith(top + os.sep)


def _refuse_link(resources_dir: Path, rel_path: str) -> None:
    """
    Refuse a path being a symbolic link, or going through one.

    Raises:
        InvalidMovePathError: it does; the real path is given.
    """
    path = PurePosixPath(rel_path)
    for step in [*reversed(path.parents), path]:
        # The resources directory itself may well be a link
        if step.name and (resources_dir / step).is_symlink():
            real = os.path.relpath(
                os.path.realpath(resources_dir / rel_path),
                os.path.realpath(resources_dir),
            )
            raise InvalidMovePathError(
                rel_path,
                f"goes through the symbolic link `{step.as_posix()}`: its real path "
                + f"is `{Path(real).as_posix()}`",
            )


def _prepare(
    resources_dir: Path, shared_dir: Path, source_arg: str, destination_arg: str
) -> _Move:
    """
    Check that the move is possible and compute it, without changing anything.

    Raises:
        MoveError: the move isn't possible.
        ManifestError: a manifest can't be read to look for imports.
        InvalidResourcesError: the backend can't be detected.
    """
    source = _rel_path(source_arg)
    destination = _rel_path(destination_arg)
    source_dir = resources_dir / source
    destination_dir = resources_dir / destination

    if not (source_dir / Constants.MANIFEST_FILE_NAME).is_file():
        raise NotAResourceGroupError(source)
    # A link on the way may lead out of the resources directory, where no
    # command would find the group again
    if not _resolves_inside(source_dir, resources_dir):
        raise InvalidMovePathError(source, "leads outside of the resources directory")
    # Moving a link would leave the group where it is, and the link dangling
    _refuse_link(resources_dir, source)
    if not _resolves_inside(destination_dir, resources_dir):
        raise InvalidMovePathError(
            destination, "leads outside of the resources directory"
        )
    if _is_inside(destination, source):
        raise InvalidMovePathError(destination, f"is inside the source `{source}`")
    if destination_dir.exists() or destination_dir.is_symlink():
        raise DestinationExistsError(destination)
    # Commands don't follow links: they would find the group, so its state
    # location, at the real path only
    _refuse_link(resources_dir, destination)
    for parent in PurePosixPath(destination).parents:
        if (resources_dir / parent / Constants.MANIFEST_FILE_NAME).is_file():
            raise NestedResourceGroupError(
                f"The destination `{destination}` is inside the resource group `{parent}`"
            )
    # The group around it may reach into it without `..`, e.g. `./<name>/x`
    for parent in PurePosixPath(source).parents:
        if (resources_dir / parent / Constants.MANIFEST_FILE_NAME).is_file():
            raise NestedResourceGroupError(
                f"The source `{source}` is inside the resource group `{parent}`"
            )

    # The checks with terraform must see the configuration used after the move,
    # which `init` completes with the dependency links
    manifest = ResourcesManifest.from_file(source_dir / Constants.MANIFEST_FILE_NAME)
    for dependency in manifest.dependencies or []:
        # `init` keeps a regular file found at a target, so only a missing one counts
        target = source_dir / dependency.target
        if not (target.is_symlink() or target.exists()):
            raise UninitializedGroupError(source)

    # A module downloaded by a group may come with a `manifest.yml`: not a group
    all_dirs = [
        (full_path, rel)
        for full_path, rel in find_all_resource_dirs(resources_dir)
        if not _in_data_dir(full_path, resources_dir)
    ]
    nested = sorted(
        rel for _, rel in all_dirs if rel != source and _is_inside(rel, source)
    )
    if nested:
        raise NestedResourceGroupError(
            f"`{source}` contains other resource groups: "
            + ", ".join(f"`{rel}`" for rel in nested)
        )

    # Its terraform files are checked by terraform itself, in the trial
    if _breaks_runbooks(source_dir, destination_dir):
        raise RelativeReferenceError(source, [Constants.MANIFEST_FILE_NAME])

    # Terraform only sees the links it reads through, not e.g. a runbook script
    targets = {
        os.path.normpath(dependency.target).replace(os.sep, "/")
        for dependency in manifest.dependencies or []
    }
    broken = _broken_links(source_dir, destination_dir, targets)
    if broken:
        raise BrokenLinkError(source, broken)

    external = _external_references(resources_dir, shared_dir, all_dirs, source)
    if external:
        raise ExternalReferenceError(source, external)

    importers: list[_Importer] = []
    for full_path, rel_path in sorted(all_dirs, key=lambda entry: entry[1]):
        manifest_file = full_path / Constants.MANIFEST_FILE_NAME
        try:
            entries = rewrite_import_sources(
                manifest_file, source, destination, dry_run=True
            )
        except UnrewritableImportsError:
            # It does import from the source: moving would break it
            raise
        except ManifestError as err:
            # Don't let an unrelated broken manifest block the move, but say so:
            # if it imports from the source, it has to be updated by hand.
            log.action(
                f"Skipping `{rel_path}`, whose imports can't be read: {err.cause}. "
                + f"Point any `imports[].from: {source}` it has at `{destination}`."
            )
            continue
        if not entries:
            continue
        if rel_path == source:
            # A self-import moves along with the group
            rel_path = destination
            manifest_file = destination_dir / Constants.MANIFEST_FILE_NAME
        importers.append(_Importer(rel_path, manifest_file, entries))

    # The same files declare it once moved, so it's only detected here
    backend = detect_backend(
        source_dir, manifest.engine.name if manifest.engine else "terraform"
    )
    return _Move(
        source=source,
        destination=destination,
        source_dir=source_dir,
        destination_dir=destination_dir,
        use_git=_is_git_tracked(resources_dir, source),
        source_placement=state_placement(backend, source),
        destination_placement=state_placement(backend, destination),
        has_runbooks=bool(manifest.runbooks),
        importers=tuple(importers),
    )


def _describe(move: _Move, dry_run: bool) -> None:
    """Print what the move does (or would do)."""
    prefix = "Would " if dry_run else "Will "
    tool = "git mv" if move.use_git else "rename"
    log.action(f"{prefix}move: {move.source} -> {move.destination} ({tool})")
    log.action(
        f"{prefix}check the plan at `{move.destination}`"
        + (" before migrating the state" if move.relocates_state else "")
        + ", putting everything back if it fails"
    )
    if move.relocates_state:
        log.action(
            f"{prefix}migrate the backend state: {_location(move.source_placement)} -> "
            + ", ".join(
                f"`{value}`"
                for value in move.destination_placement.backend_config.values()
            )
        )
    else:
        log.action(
            f"{prefix}not migrate the state: its location in the backend isn't derived "
            + "from the path"
        )
    for importer in move.importers:
        plural = "entry" if importer.entries == 1 else "entries"
        log.action(
            f"{prefix}rewrite imports of: {importer.rel_path} "
            + f"({importer.entries} {plural})"
        )
    if move.has_runbooks:
        log.action(
            f"The scripts run by the runbooks of `{move.source}` aren't checked: "
            + "update any `../` path they use by hand"
        )


def _workspaces_with_state(ctx: AppContext, full_path: Path) -> list[str]:
    """
    The workspaces in which the group has a state, `init -migrate-state` copying
    every one.

    Some backends (`pg`, `consul`, `remote`...) list the workspaces of the whole
    backend, and an empty state has nothing to lose: only those holding
    something are checked. With none, `default` is, so the plan is still
    checked (e.g. a group never applied).

    Raises:
        ErrorReturnCode: listing the workspaces or reading a state failed.
    """

    def mount() -> Terraform:
        # The environment is read when mounting: mount again once changed
        return mount_context(
            full_path,
            ctx.resources_dir,
            ctx.terraform_shared_plugin_cache_dir,
            ctx.verbose,
        )

    with_state: list[str] = []
    for workspace in mount().workspaces() or ["default"]:
        with _selected_workspace(workspace):
            if _holds_state(mount().state_pull()):
                with_state.append(workspace)
    return with_state or ["default"]


def _workspaces_with_changes(
    ctx: AppContext, full_path: Path, rel_path: str, workspaces: list[str]
) -> list[str]:
    """
    Plan a resource group in each of the given workspaces.

    Returns:
        the workspaces whose plan reports changes.

    Raises:
        ErrorReturnCode: a plan failed (other than reporting changes).
    """
    changed: list[str] = []
    for workspace in workspaces:
        label = rel_path if workspaces == ["default"] else f"{rel_path} ({workspace})"
        if workspaces != ["default"]:
            # Imports are read from this workspace too, so the groups imported
            # from must have it, as with `TF_WORKSPACE=<w> terranova plan`
            log.action(f"Planning the workspace: {workspace}")
        # Selected through the environment, so the imports are read from the same
        # workspace of their groups, as `TF_WORKSPACE=<w> terranova plan` does.
        with _selected_workspace(workspace):
            changed_here = _plan_has_changes(ctx, full_path, label)
        if changed_here:
            changed.append(workspace)
    return changed


@contextmanager
def _selected_workspace(workspace: str | None) -> Generator[None]:
    """
    Set `TF_WORKSPACE`, inherited by every terraform run, within the block.

    `None` unsets it, so terraform uses the workspace recorded in the data dir.
    """
    previous = os.environ.pop("TF_WORKSPACE", None)
    if workspace is not None:
        os.environ["TF_WORKSPACE"] = workspace
    try:
        yield
    finally:
        _ = os.environ.pop("TF_WORKSPACE", None)
        if previous is not None:
            os.environ["TF_WORKSPACE"] = previous


def _plan_has_changes(ctx: AppContext, full_path: Path, label: str) -> bool:
    """
    Plan a resource group in the selected workspace, telling whether it changes.

    Raises:
        TerraformChangeError: the plan failed (other than reporting changes).
    """
    terraform = mount_context(
        full_path,
        ctx.resources_dir,
        ctx.terraform_shared_plugin_cache_dir,
        ctx.verbose,
        import_vars=True,
    )
    try:
        _ = terraform.plan(
            input=False,
            no_color=False,
            parallelism=10,
            detailed_exitcode=True,
            rel_path=label,
        )
    except TerraformChangeError as err:
        if err.exit_code != 2:
            raise
        return True
    return False


def _data_dir(group_dir: Path) -> Path:
    """Terraform data dir of a group, `.terraform` unless `TF_DATA_DIR` says otherwise."""
    # Relative to the working directory terraform runs in: the group's. Empty
    # means unset, as for terraform.
    return group_dir / (os.environ.get("TF_DATA_DIR") or _TERRAFORM_DATA_DIR)


def _backend_record(source_dir: Path) -> tuple[str, dict[str, object]]:
    """
    Backend type and settings recorded by `init` in the data dir of the group.

    With no record, the group uses the default local backend: a configured one
    can't be planned before `init` records it, and the source was planned.

    Raises:
        UnknownBackendError: the record exists but can't be understood.
    """
    record = _data_dir(source_dir) / "terraform.tfstate"
    if not record.exists():
        return "local", {}
    try:
        raw = cast("object", json.loads(record.read_text(encoding="utf-8")))
    except (OSError, ValueError) as err:
        raise UnknownBackendError(record) from err
    backend = (
        cast("dict[str, object]", raw).get("backend") if isinstance(raw, dict) else None
    )
    if backend is None:
        return "local", {}
    if not isinstance(backend, dict):
        raise UnknownBackendError(record)
    fields = cast("dict[str, object]", backend)
    backend_type, config = fields.get("type"), fields.get("config")
    if not isinstance(backend_type, str):
        raise UnknownBackendError(record)
    return backend_type, (
        cast("dict[str, object]", config) if isinstance(config, dict) else {}
    )


def _check_state_location(
    move: _Move, backend_type: str, config: dict[str, object]
) -> None:
    """
    Check that the state is where `init` places it, derived or set in the block.

    The trial and the way back both rely on it: otherwise, they would point the
    group at an empty state.

    Raises:
        BackendKeyMismatchError: it's recorded elsewhere.
    """
    attribute = location_attribute(backend_type)
    location = move.source_placement.location
    if attribute is None or location is None:
        return
    recorded, expected = config.get(attribute), dict(location[1]).get(attribute)
    # OpenTofu accepts variables there: their value isn't known here
    if not isinstance(recorded, str) or expected is None or "${" in expected:
        return
    if recorded != expected:
        raise BackendKeyMismatchError(move.source, attribute, recorded, expected)


def _holds_state(pulled: str) -> bool:
    """
    Whether a `state pull` output is a state with something in it.

    With no state, terraform prints an empty placeholder; some backends (`gcs`,
    `azurerm`) even create an empty state when pulled. A state without any
    resource nor output has nothing to lose. An output that isn't understood
    counts as a state, to never overwrite one.
    """
    if not pulled:
        return False
    try:
        raw = cast("object", json.loads(pulled))
    except ValueError:
        return True
    if not isinstance(raw, dict):
        return True
    state = cast("dict[str, object]", raw)
    return bool(state.get("resources")) or bool(state.get("outputs"))


@contextmanager
def _restored(path: Path, content: bytes | None) -> Generator[None]:
    """Put back `content` in `path` on leaving the block, or remove it if `None`."""
    try:
        yield
    finally:
        if content is None:
            path.unlink(missing_ok=True)
        else:
            _ = path.write_bytes(content)


def _destination_has_state(ctx: AppContext, move: _Move) -> bool:
    """
    Whether the destination location already holds a state, in any workspace.

    The group's configuration is initialized with the new location in a throwaway
    data dir, so its own `.terraform` keeps pointing at the current one.

    Raises:
        ErrorReturnCode: terraform failed to read the backend.
    """
    # `init` may update the lock file of the group, which must stay as it is
    lock_file = move.source_dir / ".terraform.lock.hcl"
    lock_content = lock_file.read_bytes() if lock_file.is_file() else None
    with (
        tempfile.TemporaryDirectory(prefix="terranova-mv-") as data_dir,
        _restored(lock_file, lock_content),
    ):

        def mount() -> Terraform:
            # The environment is read when mounting: mount again once changed
            return mount_context(
                move.source_dir,
                ctx.resources_dir,
                ctx.terraform_shared_plugin_cache_dir,
                ctx.verbose,
                data_dir=Path(data_dir),
            )

        # `-reconfigure` so that a stray local state in the group isn't offered
        # for migration to the destination, `-input=false` to never prompt
        mount().init(
            backend_config=move.destination_placement.backend_config,
            reconfigure=True,
            input=False,
        )
        # Some backends (`pg`, `consul`, `remote`...) list the workspaces of the
        # whole backend, not of the location: look at the state of each of them
        for workspace in mount().workspaces() or ["default"]:
            with _selected_workspace(workspace):
                if _holds_state(mount().state_pull()):
                    return True
        return False


def _recovery(ctx: AppContext, move: _Move, progress: _Progress) -> list[str]:
    """Commands restoring the layout as it was, run from the resources directory."""
    source, destination = shlex.quote(move.source), shlex.quote(move.destination)
    # Absolute, as `..` isn't the conf dir when the resources directory is a link
    conf_dir = shlex.quote(ctx.conf_dir.absolute().as_posix())
    commands = [f"cd {shlex.quote(ctx.resources_dir.absolute().as_posix())}"]
    if progress.rewritten:
        files = " ".join(
            shlex.quote(Path(os.path.relpath(path, ctx.resources_dir)).as_posix())
            for path in progress.rewritten
        )
        # Not `git checkout`, which would also drop the user's unstaged edits
        commands.append(f"# point `imports[].from` back at `{move.source}` in: {files}")
    if progress.moved:
        tool = "git mv" if move.use_git else "mv"
        commands.append(f"{tool} {destination} {source}")
        if progress.created:
            # Left there, one would be refused as an existing destination
            parents = " ".join(
                shlex.quote(directory.relative_to(ctx.resources_dir).as_posix())
                for directory in progress.created
            )
            commands.append(f"rmdir {parents}")
    # The state at the old location is untouched: point the group back at it. When
    # it never changed, the option isn't needed (and `cloud` rejects it).
    option = " --reconfigure" if move.relocates_state else ""
    commands.append(f"terranova --conf-dir {conf_dir} init {source}{option}")
    if progress.copied:
        # Otherwise a new attempt is refused, the location holding a state
        commands.append(
            "# before moving again, delete the state copied at the backend "
            + f"{_location(move.destination_placement)}, in every workspace"
        )
    return commands


def _move_files(ctx: AppContext, move: _Move, back: bool = False) -> None:
    """
    Move the group to its destination (or `back` to its source).

    Raises:
        ErrorReturnCode: `git mv` failed.
        OSError: the rename failed.
    """
    source, destination = (
        (move.destination, move.source) if back else (move.source, move.destination)
    )
    (ctx.resources_dir / destination).parent.mkdir(parents=True, exist_ok=True)
    if move.use_git:
        Git(ctx.resources_dir).mv(Path(source), Path(destination))
    else:
        os.rename(ctx.resources_dir / source, ctx.resources_dir / destination)


def _missing_parents(directory: Path) -> list[Path]:
    """The parents of `directory` that don't exist yet, deepest first."""
    return [parent for parent in directory.parents if not parent.exists()]


def _remove_created(progress: _Progress) -> None:
    """Remove the directories created for the destination, unless used since."""
    for directory in progress.created:
        try:
            directory.rmdir()
        except OSError:
            # Not created in the end, or no longer empty: as are the ones above
            continue
    progress.created.clear()


def _rewrite_imports(move: _Move, progress: _Progress) -> None:
    """
    Point the imports at the destination, keeping each manifest as it was.

    Raises:
        ManifestError: a manifest can't be rewritten.
        OSError: a manifest can't be read.
    """
    for importer in move.importers:
        log.action(f"Rewriting imports of: {importer.rel_path}")
        progress.originals[importer.manifest] = importer.manifest.read_bytes()
        # Before writing, so an interruption can't leave it out of the way back
        progress.rewritten.append(importer.manifest)
        _ = rewrite_import_sources(importer.manifest, move.source, move.destination)


def _trial(ctx: AppContext, move: _Move, workspaces: list[str]) -> str | None:
    """
    Initialize and plan the group at its destination, with the state still at
    the old location: terraform resolves every path, so a broken one fails.

    Returns:
        why the group doesn't work there, `None` if it does.

    Raises:
        Exit: a manifest can't be read.
        click.Abort, KeyboardInterrupt: interrupted.
    """
    try:
        location = (
            f"the backend {_location(move.source_placement)}"
            if move.relocates_state
            else "the same state"
        )
        log.action(f"Trying: {move.destination}, with {location}")
        init_resource_group(ctx, move.destination_dir, placement=move.source_placement)
        changed = _workspaces_with_changes(
            ctx, move.destination_dir, move.destination, workspaces
        )
    except ErrorReturnCode:
        return "terraform failed there"
    if changed:
        return "its plan reports changes in: " + ", ".join(changed)
    return None


def _put_back(ctx: AppContext, move: _Move, progress: _Progress) -> None:
    """
    Undo the move before any state migrated: manifests, files, then `init`.

    Raises:
        ErrorReturnCode: `git mv` or terraform failed.
        OSError: a file can't be written back or renamed.
    """
    log.action(f"Putting back: {move.destination} -> {move.source}")
    for manifest in reversed(progress.rewritten):
        _ = manifest.write_bytes(progress.originals[manifest])
    progress.rewritten.clear()
    try:
        _move_files(ctx, move, back=True)
    except ErrorReturnCode:
        # `git mv` interrupted between the rename and its index: git doesn't know
        # the destination, and renaming back is all there is to undo
        if move.source_dir.exists():
            raise
        os.rename(move.destination_dir, move.source_dir)
    progress.moved = False
    _remove_created(progress)
    try:
        # The dependency links again for the previous depth
        init_resource_group(ctx, move.source_dir, placement=move.source_placement)
    finally:
        for name, (target, is_directory) in progress.links.items():
            link = move.source_dir / name
            if not os.path.lexists(link):
                os.symlink(target, link, target_is_directory=is_directory)


def _execute(
    ctx: AppContext, move: _Move, yes: bool, workspaces: list[str], remote: bool
) -> None:
    """Move the files and the imports, try them, migrate the state and verify."""
    progress = _Progress()

    def incomplete(step: str) -> Exit:
        log.failure(
            f"move `{move.source}` to `{move.destination}`",
            IncompleteMoveError(step, _recovery(ctx, move, progress)),
        )
        return Exit(code=1)

    log.action(f"Moving: {move.source} -> {move.destination}")
    refusal: MoveError | None = None
    step = "move the files"
    progress.created = _missing_parents(move.destination_dir)
    progress.links = {
        path.name: (os.readlink(path), path.is_dir())
        for path in move.source_dir.iterdir()
        if path.is_symlink()
    }
    try:
        _move_files(ctx, move)
        progress.moved = True
        step = "rewrite the imports"
        # Before the trial: a self-import must already name the destination
        _rewrite_imports(move, progress)
        step = "try the group at the new location"
        broken = _trial(ctx, move, workspaces)
        if broken is not None:
            # Said now: the refusal isn't shown if putting back fails
            log.action(f"`{move.source}` doesn't work there: {broken}")
            refusal = BrokenAtDestinationError(move.source, move.destination, broken)
    # Failed or interrupted (Ctrl+C): nothing migrated yet, so put everything back
    except (
        ErrorReturnCode,
        ManifestError,
        OSError,
        Exit,
        click.Abort,
        KeyboardInterrupt,
    ) as err:
        # The files may have moved even so, when interrupted just after
        progress.moved = os.path.lexists(move.destination_dir) and not os.path.lexists(
            move.source_dir
        )
        interrupted = isinstance(err, click.Abort | KeyboardInterrupt)
        if not progress.moved:
            _remove_created(progress)
            if interrupted:
                raise
            log.fatal(step, cast("Exception", err))
        if not interrupted and not isinstance(err, Exit):
            log.failure(step, cast("Exception", err))
        refusal = MoveError(
            f"{'Interrupted' if interrupted else 'Failed'} while trying to {step}. "
            + "Everything was put back as it was"
        )
    if refusal is not None:
        step = "put everything back"
        try:
            _put_back(ctx, move, progress)
        except (ErrorReturnCode, OSError, Exit, click.Abort, KeyboardInterrupt) as err:
            raise incomplete(step) from err
        log.fatal(f"move `{move.source}` to `{move.destination}`", refusal)

    if not move.relocates_state:
        # The trial left the group initialized, and planned, on its final state
        return

    step = "migrate the backend state"
    try:
        log.action(f"Migrating the backend state: {move.source} -> {move.destination}")
        # Terraform knows the old location from the trial, so the new one with
        # `-migrate-state` copies the state, whatever the backend.
        progress.copied = remote
        init_resource_group(
            ctx,
            move.destination_dir,
            migrate_state=True,
            force_copy=yes,
            placement=move.destination_placement,
        )

        step = "verify the plan at the new location"
        log.action(f"Verifying: {move.destination}")
        # The same workspaces as before the move: one whose state didn't come
        # along must show, not be skipped as empty
        changed = _workspaces_with_changes(
            ctx, move.destination_dir, move.destination, workspaces
        )
    except (ManifestError, OSError) as err:
        log.failure(step, err)
        raise incomplete(step) from err
    # Interrupted (Ctrl+C, or terraform's prompt declined) or failed: the state
    # may be copied already, so the way back must be shown in every case.
    except (ErrorReturnCode, Exit, click.Abort, KeyboardInterrupt) as err:
        raise incomplete(step) from err
    if changed:
        raise incomplete(
            "verify the plan at the new location, which reports changes in: "
            + ", ".join(changed)
        )


def _run(ctx: AppContext, move: _Move, yes: bool) -> bool:
    """
    Check the move with terraform, confirm it, then execute it.

    Returns:
        whether the state was copied between backend locations, the previous one
        being left in place: a local state moves with the directory instead.
    """
    log.action(f"Checking pending changes: {move.source}")
    try:
        workspaces = _workspaces_with_state(ctx, move.source_dir)
        changed = _workspaces_with_changes(
            ctx, move.source_dir, move.source, workspaces
        )
    except ErrorReturnCode as err:
        # Without a data dir, terraform fails when a backend is configured. It's
        # not checked up front: a group on the default local backend and built-in
        # providers only has none, its state being in the moved directory itself.
        initialized = _data_dir(move.source_dir).is_dir()
        log.fatal(
            f"plan `{move.source}`",
            err if initialized else UninitializedGroupError(move.source),
        )
    if changed:
        log.fatal(
            f"move `{move.source}` to `{move.destination}`",
            PendingChangesError(move.source, changed),
        )

    try:
        backend_type, config = _backend_record(move.source_dir)
        _check_state_location(move, backend_type, config)
    except MoveError as err:
        log.fatal(f"move `{move.source}` to `{move.destination}`", err)
    # The default local backend keeps the state in the moved directory itself, and a
    # location which isn't derived from the path stays: the state found there would
    # be the group's own
    remote = backend_type != "local" and move.relocates_state
    if remote:
        destination = _location(move.destination_placement)
        log.action(f"Checking the destination backend {destination}")
        try:
            occupied = _destination_has_state(ctx, move)
        except ErrorReturnCode as err:
            log.fatal(f"check the backend {destination}", err)
        if occupied:
            log.fatal(
                f"move `{move.source}` to `{move.destination}`",
                DestinationStateExistsError(destination),
            )

    if not yes:
        _ = click.confirm(
            f"Move `{move.source}` to `{move.destination}`"
            + (" and migrate its state?" if move.relocates_state else "?"),
            abort=True,
        )

    _execute(ctx, move, yes, workspaces, remote)
    return remote


@click.command("mv")
@click.argument("source", type=str, shell_complete=complete_resource_path)
@click.argument("destination", type=str)
@click.option(
    "--dry-run",
    help="Report the move, the state location change and the imports to rewrite "
    + "without changing anything.",
    is_flag=True,
    default=False,
)
@click.option(
    "--yes",
    "-y",
    help="Don't ask for confirmation, including terraform's own prompt to copy the state.",
    is_flag=True,
    default=False,
)
@click.pass_obj
def mv(
    ctx: AppContext, source: str, destination: str, dry_run: bool, yes: bool
) -> None:
    """Move a resource group and migrate its backend state to the new path."""
    try:
        move = _prepare(ctx.resources_dir, ctx.shared_dir, source, destination)
    except (MoveError, ManifestError, InvalidResourcesError) as err:
        log.fatal(f"move `{source}` to `{destination}`", err)

    _describe(move, dry_run)
    if dry_run:
        return

    # `mv` handles every workspace itself: one already selected by the user
    # mustn't leak into the `init`, workspace and state commands.
    with _selected_workspace(None):
        copied = _run(ctx, move, yes)

    log.success(f"move `{move.source}` to `{move.destination}`")
    if copied:
        log.action(
            f"The previous state at backend {_location(move.source_placement)} was left in place: "
            + "delete it once you're satisfied with the move."
        )
