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
import re
from abc import ABC
from pathlib import Path
from typing import cast, override

import click
from click import Parameter
from click.exceptions import Exit
from click.shell_completion import CompletionItem
from proclet import ErrorReturnCode

from terranova.binds import Git, Terraform
from terranova.engines import default_engine_manager
from terranova.exceptions import (
    EngineError,
    GitBaseRefError,
    GitRepositoryError,
    GraphError,
    ImportOutputError,
    InvalidResourcesError,
    ManifestError,
    MissingResourcesPathError,
    NoOutputsError,
    OutsideResourcesPathError,
    SelfImportNotReadyError,
)
from terranova.executor import ResourceGroupResult, ResourceGroupTask, create_executor
from terranova.graph import (
    Wave,
    build_dependency_graph,
    compute_waves,
    normalize_rel_path,
    with_dependents,
)
from terranova.resources import Resource, ResourcesFinder, ResourcesManifest, Selector
from terranova.ui import ParallelProgress
from terranova.utils import AppContext, Constants, log

auto_scope_option = click.option(
    "--auto-scope",
    "-A",
    help="Scope to resource groups affected by the current git diff (working "
    + "tree and staged changes vs HEAD, plus untracked files) instead of an "
    + "explicit `path`.",
    is_flag=True,
)
"""Shared `--auto-scope`/`-A` option for `plan`, `apply`, `destroy` and `docs`."""

base_option = click.option(
    "--base",
    help="With `--auto-scope`, compare against the merge base of this git ref "
    + "and HEAD (e.g. `origin/main`) instead of HEAD, so changes already "
    + "committed on the branch are included.",
    type=str,
    default=None,
)
"""Shared `--base` option, only valid together with `--auto-scope`."""

include_dependents_option = click.option(
    "--include-dependents",
    help="With `--auto-scope`, also include the resource groups that import "
    + "(directly or not) from a selected one, ordered after their sources.",
    is_flag=True,
)
"""Shared `--include-dependents` option, only valid together with `--auto-scope`."""

flat_strategy_option = click.option(
    "--strategy",
    help="Execution strategy across resource groups: `sequential` (default) runs "
    + "one after another; `parallel` runs them concurrently.",
    type=click.Choice(["sequential", "parallel"], case_sensitive=False),
    default="sequential",
)
"""Shared `--strategy` option for commands with no cross-project dependency
ordering concern (`fmt`, `validate` - see `terranova.commands.execution.flat_wave`).
`plan`/`apply` define their own, worded around dependency order."""

group_concurrency_option = click.option(
    "--group-concurrency",
    help="With `--strategy parallel`, the maximum number of resource groups run "
    + "concurrently. Distinct from terraform's own per-process resource "
    + "concurrency. Defaults to the number of CPU cores.",
    type=int,
    default=None,
)
"""Shared `--group-concurrency` option, used by `plan`, `apply`, `fmt` and `validate`."""


class SelectorType(click.ParamType[Selector]):
    """Selector param typing for click."""

    name: str = "selector"

    @override
    def convert(
        self, value: object, param: Parameter | None, ctx: click.Context | None
    ) -> Selector:
        if not isinstance(value, str):
            self.fail(f"{value!r} isn't a valid selector", param, ctx)

        data = value.split("=", maxsplit=1)
        return Selector(name=data[0], value=None if len(data) == 1 else data[1])


def _completion_resources_dir(ctx: click.Context) -> Path:
    """Resolve the resources dir from the root `--conf-dir` during shell completion."""
    conf_dir = cast("Path", ctx.find_root().params["conf_dir"])
    return conf_dir / "resources"


def complete_resource_path(
    ctx: click.Context, param: Parameter, incomplete: str
) -> list[CompletionItem]:
    """Shell completion of resource group paths, relative to the resources dir."""
    _ = param
    try:
        resources_dir = _completion_resources_dir(ctx)
        rel_paths = sorted(rel for _, rel in find_all_resource_dirs(resources_dir))
    except OSError:
        return []
    return [CompletionItem(rel) for rel in rel_paths if rel.startswith(incomplete)]


def complete_runbook_name(
    ctx: click.Context, param: Parameter, incomplete: str
) -> list[CompletionItem]:
    """Shell completion of runbook names of the resource group given as `path`."""
    _ = param
    path = cast("str | None", ctx.params.get("path"))
    if not path:
        return []
    manifest_path = _completion_resources_dir(ctx) / path / Constants.MANIFEST_FILE_NAME
    try:
        manifest = ResourcesManifest.from_file(manifest_path)
    except (ManifestError, OSError):
        return []
    return [
        CompletionItem(runbook.name)
        for runbook in manifest.runbooks or []
        if runbook.name.startswith(incomplete)
    ]


def read_manifest(path: Path) -> "ResourcesManifest":
    """
    Read the resources manifest if possible.
    This function handle errors by logging and exiting.

    Args:
        path: path to manifest directory.

    Returns:
        the manifest.
    """
    try:
        return ResourcesManifest.from_file(path / Constants.MANIFEST_FILE_NAME)
    except ManifestError as err:
        log.fatal("read manifest", err)


def parse_execution_plan(text: str) -> dict[str, str]:
    """
    Parse a saved `.tnplan` file's content into `rel_path -> base64 plan bytes`.

    The file path comes straight from the CLI argument, so its content is
    untrusted input (hand-edited, corrupted, or from an unrelated JSON file) -
    validate its shape instead of casting `json.loads()`'s `Any` result
    straight to `dict[str, str]`, which would just push a confusing failure
    (e.g. `b64decode()` choking on a non-string value) further downstream.

    Raises:
        ValueError: if `text` isn't valid JSON.
        TypeError: if `text` is valid JSON but not a flat object of string values.
    """
    raw = cast("object", json.loads(text))
    if not isinstance(raw, dict):
        raise TypeError("Not a valid .tnplan file: expected a JSON object.")
    execution_plan: dict[str, str] = {}
    for key, value in cast("dict[object, object]", raw).items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError(
                "Not a valid .tnplan file: expected string keys and values."
            )
        execution_plan[key] = value
    return execution_plan


def write_execution_plan(out: Path, execution_plan: dict[str, str]) -> None:
    """Write an execution plan to a `.tnplan` file, the counterpart to `parse_execution_plan`."""
    out.write_text(json.dumps(execution_plan))


def discover_resources(
    path: Path, selectors: list[Selector] | None = None
) -> list[Resource]:
    """
    Discover resources in every terraform configuration files.
    This function handle errors by logging and exiting.

    Args:
        path: path to resources directory.
        selectors: list of selectors.

    Returns:
        list of resources.
    """
    try:
        return ResourcesFinder.find_in_dir(path, selectors)
    except InvalidResourcesError as err:
        log.fatal(
            f"discover resources at `{path.as_posix()}`",
            err,
        )


def find_all_resource_dirs(
    resources_dir: Path, search_dir: Path | None = None
) -> list[tuple[Path, str]]:
    """
    Find all path where there is a resource manifest.

    Args:
        resources_dir: the resources root, relative paths are computed from it.
        search_dir: restrict the search to this directory (defaults to
            `resources_dir`).

    Returns:
        list of all path.
    """
    paths: list[tuple[Path, str]] = []
    resources_dir_path = resources_dir.as_posix()
    resources_dir_prefix_len = len(resources_dir_path) + 1
    for path, _, files in os.walk(search_dir or resources_dir):
        for file in files:
            if os.path.basename(file) == Constants.MANIFEST_FILE_NAME:
                # Always `/`-separated: the rel_path is a portable key (plan files, state, graph)
                paths.append(
                    (Path(path), path[resources_dir_prefix_len:].replace(os.sep, "/"))
                )
    return paths


def resource_dirs(resources_dir: Path, path: str | None) -> list[tuple[Path, str]]:
    """
    List of all resource dirs to interact with.

    Args:
        resources_dir: the resources root.
        path: use a specific path.

    Returns:
        list of all resource dirs.
    """
    if not path:
        return find_all_resource_dirs(resources_dir)
    # Checked lexically (not `resolve()`) so `rel_path` slicing in
    # `find_all_resource_dirs` stays aligned with `resources_dir`.
    rel = Path(os.path.normpath(path))
    if rel.is_absolute() or rel.anchor or (rel.parts and rel.parts[0] == os.pardir):
        log.fatal(
            f"find resources at `{path}`",
            OutsideResourcesPathError(path, resources_dir),
        )
    search_dir = resources_dir.joinpath(rel)
    # `os.walk` silently yields nothing for a missing dir: fail loudly instead.
    if not search_dir.is_dir():
        log.fatal(f"find resources at `{path}`", MissingResourcesPathError(search_dir))
    return find_all_resource_dirs(resources_dir, search_dir)


def _match_resource_dirs(
    resources_dir: Path,
    all_dirs: list[tuple[Path, str]],
    changed_files: list[Path],
) -> list[tuple[Path, str]]:
    """Map each changed file to its nearest ancestor resource-group dir, deduped."""
    resources_root = resources_dir.resolve()
    by_full_path = {
        full_path.resolve(): (full_path, rel_path) for full_path, rel_path in all_dirs
    }

    matched: dict[Path, tuple[Path, str]] = {}
    for changed_file in changed_files:
        current = changed_file.resolve().parent
        while True:
            if current in by_full_path:
                matched[current] = by_full_path[current]
                break
            if current == resources_root or resources_root not in current.parents:
                break
            current = current.parent

    return sorted(matched.values(), key=lambda entry: entry[1])


def _match_shared_dependents(
    shared_dir: Path,
    all_dirs: list[tuple[Path, str]],
    changed_files: list[Path],
) -> list[tuple[Path, str]]:
    """
    Resource-group dirs whose manifest `dependencies` cover a changed shared file.

    A dependency `source` is a file or a directory below `shared_dir`; a changed
    file matches it when it is that file or lives inside that directory. Manifests
    are only read when at least one changed file is below `shared_dir`.
    """
    shared_root = shared_dir.resolve()
    # Resolve the parent only: a changed file may itself be a symlink to shared.
    changed_shared = [
        resolved
        for resolved in (f.parent.resolve() / f.name for f in changed_files)
        if resolved.is_relative_to(shared_root)
    ]
    if not changed_shared:
        return []

    matched: list[tuple[Path, str]] = []
    for full_path, rel_path in all_dirs:
        manifest = read_manifest(full_path)
        for dependency in manifest.dependencies or []:
            source = (shared_root / dependency.source).resolve()
            if any(changed.is_relative_to(source) for changed in changed_shared):
                matched.append((full_path, rel_path))
                break
    return matched


def expand_with_dependents(
    resources_dir: Path, selected: list[tuple[Path, str]]
) -> list[tuple[Path, str]]:
    """Add to `selected` every group that transitively imports from one of them."""
    if not selected:
        return selected
    all_dirs = find_all_resource_dirs(resources_dir)
    manifests = {rel_path: read_manifest(full_path) for full_path, rel_path in all_dirs}
    graph = build_dependency_graph(all_dirs, manifests)
    keep = with_dependents(
        graph, {normalize_rel_path(rel_path) for _, rel_path in selected}
    )
    return sorted(
        (entry for entry in all_dirs if normalize_rel_path(entry[1]) in keep),
        key=lambda entry: entry[1],
    )


_LOCK_FILE_HASHES = re.compile(r"^\s*hashes\s*=\s*\[.*?\]\n?", re.MULTILINE | re.DOTALL)
"""The checksums of a provider in a `.terraform.lock.hcl`."""


def _is_init_lock_file(
    git: Git, root: Path, rel: str, base_commit: str, untracked: set[str]
) -> bool:
    """
    Whether a changed file is a lock file as `terranova init` writes it.

    That is an untracked one, or one with other checksums (e.g. of another platform)
    for the same providers. Otherwise, running `init` on a fresh clone could make
    every group look changed.
    """
    path = root / rel
    if path.name != ".terraform.lock.hcl":
        return False
    if rel in untracked:
        return True
    try:
        before = git.show(base_commit, rel)
        after = path.read_text(Constants.ENCODING_UTF_8)
    except (ErrorReturnCode, OSError):  # Added or deleted
        return False
    return _LOCK_FILE_HASHES.sub("", before) == _LOCK_FILE_HASHES.sub("", after)


def auto_scope_resource_dirs(
    conf_dir: Path, resources_dir: Path, base: str | None = None
) -> list[tuple[Path, str]]:
    """
    Scope resource dirs to those affected by the current git diff (working
    tree and staged changes vs HEAD, including untracked files).
    A change below the `shared` dir also selects every group depending on it.
    With `base`, changes are taken relative to the merge base of `base` and HEAD.
    A lock file written by `terranova init` isn't a change.
    This function handle errors by logging and exiting.
    """
    # `conf_dir` is guaranteed to exist (`--conf-dir` requires it), unlike
    # `resources_dir` (e.g. before a first `terranova init`) - using it as
    # `cwd` avoids a spurious `CommandNotFound` from `Popen` failing to chdir.
    git = Git(conf_dir)
    try:
        root = Path(git.repo_root())
    except ErrorReturnCode:
        log.fatal(
            f"resolve the git repository at `{conf_dir.as_posix()}`",
            GitRepositoryError(conf_dir),
        )
    git.cwd(root)
    base_commit = "HEAD"
    if base is not None:
        try:
            base_commit = git.merge_base(base)
        except ErrorReturnCode:
            log.fatal(f"resolve the git base ref `{base}`", GitBaseRefError(base))
    untracked = set(git.untracked_files())
    changed_files = [
        root / rel
        for rel in git.changed_files(base_commit)
        if not _is_init_lock_file(git, root, rel, base_commit, untracked)
    ]

    all_dirs = find_all_resource_dirs(resources_dir)
    matched = dict(_match_resource_dirs(resources_dir, all_dirs, changed_files))
    shared_dir = AppContext(conf_dir=conf_dir).shared_dir
    for full_path, rel_path in _match_shared_dependents(
        shared_dir, all_dirs, changed_files
    ):
        matched[full_path] = rel_path
    return sorted(matched.items(), key=lambda entry: entry[1])


def check_base_requires_auto_scope(auto_scope: bool, base: str | None) -> None:
    """Reject `--base` given without `--auto-scope`."""
    if base is not None and not auto_scope:
        raise click.UsageError("`--base` requires `--auto-scope`/`-A`.")


def check_dependents_require_auto_scope(
    auto_scope: bool, include_dependents: bool
) -> None:
    """Reject `--include-dependents` given without `--auto-scope`."""
    if include_dependents and not auto_scope:
        raise click.UsageError("`--include-dependents` requires `--auto-scope`/`-A`.")


def resolve_resource_dirs(
    conf_dir: Path,
    resources_dir: Path,
    path: str | None,
    auto_scope: bool,
    base: str | None = None,
) -> list[tuple[Path, str]]:
    """Shared `path`/`--auto-scope` resolution for `plan`, `destroy` and `docs`."""
    check_base_requires_auto_scope(auto_scope, base)
    if auto_scope and path:
        raise click.UsageError(
            "`--auto-scope`/`-A` can't be combined with an explicit `path`."
        )
    if auto_scope:
        return auto_scope_resource_dirs(conf_dir, resources_dir, base)
    return resource_dirs(resources_dir, path)


def mount_context(
    full_path: Path,
    resources_dir: Path,
    plugin_cache_dir: Path,
    verbose: bool = False,
    manifest: ResourcesManifest | None = None,
    import_vars: bool = False,
    data_dir: Path | None = None,
) -> Terraform:
    """
    Mount the terraform context by importing variables if needed.

    `data_dir` replaces the group's `.terraform`, see `Terraform`.
    """
    # Ensure manifest exists and can be read
    if not manifest:
        manifest = read_manifest(full_path)

    # Import variables
    variables = None
    if import_vars:
        # A self-import can't be resolved here: at `plan`/`apply` time this
        # group's own state may not have the output yet (or may be about to
        # change), so it's skipped - only `terranova runbook` resolves it,
        # from the state that resulted from this group's own apply.
        self_rel_path = normalize_rel_path(os.path.relpath(full_path, resources_dir))
        variables = extract_import_vars(
            manifest,
            resources_dir,
            plugin_cache_dir,
            verbose,
            self_rel_path=self_rel_path,
        )
    # Cache hit when `EngineManager.prepare` already ran (plan/apply), so no download here
    engine_name = manifest.engine.name if manifest.engine else "terraform"
    try:
        binary = default_engine_manager().resolve(manifest.engine)
    except EngineError as err:
        log.fatal(f"resolve {engine_name} engine", err)
    return Terraform(
        full_path,
        plugin_cache_dir,
        variables,
        verbose,
        binary,
        engine_name,
        data_dir=data_dir,
    )


class TerraformTask(ResourceGroupTask, ABC):
    """A `ResourceGroupTask` that runs terraform against its resource group."""

    def __init__(
        self,
        full_path: Path,
        rel_path: str,
        resources_dir: Path,
        plugin_cache_dir: Path,
        verbose: bool = False,
        quiet: bool = False,
    ) -> None:
        """Init terraform task."""
        super().__init__(full_path, rel_path, quiet=quiet)
        self._resources_dir: Path = resources_dir
        self._plugin_cache_dir: Path = plugin_cache_dir
        self._verbose: bool = verbose

    def mount(
        self,
        manifest: ResourcesManifest | None = None,
        import_vars: bool = False,
    ) -> Terraform:
        """Mount the terraform context of this task's resource group."""
        return mount_context(
            self.full_path,
            self._resources_dir,
            self._plugin_cache_dir,
            self._verbose,
            manifest=manifest,
            import_vars=import_vars,
        )


def extract_import_vars(
    manifest: ResourcesManifest,
    resources_dir: Path,
    plugin_cache_dir: Path,
    verbose: bool = False,
    *,
    self_rel_path: str | None = None,
    resolve_self: bool = False,
) -> dict[str, str]:
    """
    Extract import variables from manifest.

    A self-import (`from` resolves to `self_rel_path`, the manifest's own resource
    group) is only resolved when `resolve_self` is set - `terranova runbook` is the
    only caller that passes it, since it runs after the group's own apply and can
    read its resulting state. Every other caller (`plan`/`apply`/`destroy`/`taint`/
    `untaint`/`define`, via `mount_context`) mounts the group before or during that
    apply, where its own output can't be resolved yet, so such an import is skipped
    instead of being resolved eagerly.
    """
    variables: dict[str, str] = {}
    if manifest.imports:
        for importer in manifest.imports:
            is_self_import = self_rel_path is not None and (
                normalize_rel_path(importer.source) == self_rel_path
            )
            if is_self_import and not resolve_self:
                continue
            target = importer.target if importer.target else importer.resource
            variables[target] = extract_output_var(
                importer.source,
                importer.resource,
                resources_dir,
                plugin_cache_dir,
                verbose,
                is_self=is_self_import,
                importer=self_rel_path,
            )
    return variables


def extract_output_var(
    path: str,
    name: str,
    resources_dir: Path,
    plugin_cache_dir: Path,
    verbose: bool = False,
    *,
    is_self: bool = False,
    importer: str | None = None,
) -> str:
    """Show output values from your root module."""
    # Construct resources path
    full_path = resources_dir.joinpath(path)

    # Mount terraform context
    terraform = mount_context(full_path, resources_dir, plugin_cache_dir, verbose)

    # Execute output command
    try:
        return terraform.output(name)
    except (ErrorReturnCode, NoOutputsError) as err:
        if is_self:
            raise SelfImportNotReadyError(path, name) from err
        log.failure(
            f"resolve import `{name}` from `{path}`"
            + (f" for `{importer}`" if importer else ""),
            ImportOutputError(path, name, importer),
        )
        exit_code = err.exit_code if isinstance(err, ErrorReturnCode) else 1
        raise Exit(code=exit_code) from err


def execute_tasks(
    strategy: str,
    tasks: list[ResourceGroupTask],
    fail_at_end: bool,
    waves: list[Wave],
    group_concurrency: int | None,
) -> list[ResourceGroupResult]:
    """
    Run `tasks` with the selected strategy.

    Owns the live status display's lifecycle for the parallel executor - the
    executor itself never renders anything, see `terranova.ui.ParallelProgress`
    and `terranova.executor.ExecutorObserver`.
    """
    if strategy == "parallel":
        ui = ParallelProgress(total=len(tasks))
        executor = create_executor(
            "parallel", max_workers=group_concurrency, observer=ui
        )
        with ui:
            return executor.run(tasks, fail_at_end, waves=waves)
    return create_executor("sequential").run(tasks, fail_at_end, waves=waves)


def flat_wave(paths: list[tuple[Path, str]]) -> list[Wave]:
    """
    A single wave containing every discovered rel_path.

    For commands with no cross-project dependency ordering concern - `fmt` and
    `validate` never resolve manifest `imports` (they don't call `mount_context`
    with `import_vars=True`), so there's nothing to build a dependency graph
    from and every project is safe to run concurrently with every other.
    """
    return [[rel_path for _, rel_path in paths]]


def read_manifests_and_waves(
    paths: list[tuple[Path, str]],
) -> tuple[dict[str, ResourcesManifest], list[Wave]]:
    """
    Read every manifest once and compute dependency-ordered waves from it.

    Used by `plan`/`apply`, and by `destroy` in reverse: they run many groups while
    resolving manifest `imports` (via `mount_context(..., import_vars=True)`) and
    therefore need dependency ordering; see `flat_wave` for commands that don't.
    """
    manifests = {rel_path: read_manifest(full_path) for full_path, rel_path in paths}

    # Download pinned engines before the executor phase, so tasks never race on it
    try:
        default_engine_manager().prepare(manifests.values())
    except EngineError as err:
        log.fatal("prepare terraform engines", err)
    graph = build_dependency_graph(paths, manifests)
    try:
        waves = compute_waves(graph)
    except GraphError as err:
        log.fatal("compute execution waves", err)
    return manifests, waves


def engine_versions_in_use(ctx: AppContext) -> set[tuple[str, str]]:
    """
    `(engine_name, version)` pairs pinned by any manifest under `ctx.resources_dir`.

    Used by `terranova runtime ls/rm/prune` to flag or gate cached versions;
    the identity rule (exclude `system`, dedup by name+version) is the same
    one `EngineManager.prepare()` uses before downloading, via
    `pinned_engines()`, so the two never diverge.
    """
    paths = find_all_resource_dirs(ctx.resources_dir)
    manifests = [read_manifest(full_path) for full_path, _ in paths]
    return set(default_engine_manager().pinned_engines(manifests))
