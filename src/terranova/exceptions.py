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
from pathlib import Path


class ExplainedError(Exception):
    """
    Represents an explained error.
    The error should contain the cause and a possible resolution.
    """

    def __init__(self, cause: str, resolution: str | None = None) -> None:
        """Init explained error."""
        super().__init__(cause)
        self.__cause = cause
        self.__resolution = resolution

    @property
    def cause(self) -> str:
        """
        Returns:
            cause of the error.
        """
        return self.__cause

    @property
    def resolution(self) -> str | None:
        """
        Returns:
            possible resolution of the error.
        """
        return self.__resolution


class ManifestError(ExplainedError):
    """Represents an invalid manifest."""


class InvalidManifestError(ManifestError):
    """Represents an invalid manifest error."""

    def __init__(self, path: Path) -> None:
        """Init invalid manifest error."""
        super().__init__(
            cause=f"Invalid `manifest.yml` file at `{path.as_posix()}`",
            resolution="Check the syntax or the version of the manifest.",
        )


class VersionManifestError(ManifestError):
    """Represents an version manifest error."""

    def __init__(self, version: str) -> None:
        """Init version manifest error."""
        super().__init__(
            cause=f"Manifest version `v{version}` isn't supported",
            resolution="Upgrade `terranova` version or downgrade manifest version.",
        )


class MissingManifestError(ManifestError):
    """Represents a missing manifest error."""

    def __init__(self, path: Path) -> None:
        """Init missing manifest error."""
        super().__init__(
            cause=f"Missing `manifest.yml` file at `{path.as_posix()}`",
            resolution="Create a manifest or use another location.",
        )


class UnreadableManifestError(ManifestError):
    """Represents an unreadable manifest error"""

    def __init__(self, path: Path) -> None:
        """Init missing manifest error."""
        super().__init__(
            cause=f"Unreadable `manifest.yml` file at `{path.as_posix()}`",
            resolution="Use the right user or change permissions.",
        )


class UnrewritableImportsError(ManifestError):
    """Represents imports that point at a resource group but can't be rewritten."""

    def __init__(self, path: Path, source: str) -> None:
        """Init unrewritable imports error."""
        super().__init__(
            cause=(
                f"The `imports[].from: {source}` of `{path.as_posix()}` can't be "
                + "rewritten"
            ),
            resolution=(
                "Fix the manifest (a duplicate key, a quoted value over several "
                + "lines...), then try again."
            ),
        )


class InvalidResourcesError(ExplainedError):
    """Represents an invalid resources configuration."""


class InteractiveApprovalError(ExplainedError):
    """Represents a request for interactive approval where it can't be honored."""

    def __init__(self) -> None:
        """Init interactive approval error."""
        super().__init__(
            cause=(
                "`--strategy parallel` runs multiple `terraform apply` "
                "processes at once, so none of them can prompt for "
                "interactive approval."
            ),
            resolution=(
                "Pass `--auto-approve`, or apply a saved plan "
                "(`terranova plan --out ...` then `terranova apply <file>.tnplan`)."
            ),
        )


class MissingResourcesPathError(ExplainedError):
    """Represents a resources path that doesn't exist or isn't a directory."""

    def __init__(self, path: Path) -> None:
        """Init missing resources path error."""
        super().__init__(
            cause=f"`{path.as_posix()}` doesn't exist or isn't a directory",
            resolution="Pass a path relative to the resources directory, "
            + "or omit it to target every resource group.",
        )


class OutsideResourcesPathError(ExplainedError):
    """Represents a resources path that points outside the resources directory."""

    def __init__(self, path: str, resources_dir: Path) -> None:
        """Init outside resources path error."""
        super().__init__(
            cause=f"`{path}` is outside the resources directory "
            + f"`{resources_dir.as_posix()}`",
            resolution="Pass a path relative to the resources directory, "
            + "without leading `..` or an absolute path.",
        )


class GitRepositoryError(ExplainedError):
    """Represents a failure to resolve the git repository backing the resources directory."""

    def __init__(self, resources_dir: Path) -> None:
        """Init git repository error."""
        super().__init__(
            cause=f"`{resources_dir.as_posix()}` isn't inside a git repository",
            resolution="Run `--auto-scope` from a git-managed directory, or omit the flag.",
        )


class GitBaseRefError(ExplainedError):
    """Represents a failure to resolve the git base ref given to `--base`."""

    def __init__(self, ref: str) -> None:
        """Init git base ref error."""
        super().__init__(
            cause=f"can't compute the merge base between `{ref}` and HEAD",
            resolution="Check that the ref exists and that the history is available "
            + "(e.g. `fetch-depth: 0` on a CI checkout).",
        )


class GraphError(ExplainedError):
    """Represents an error building a dependency graph between resource groups."""


class CyclicImportError(GraphError):
    """Represents a cyclic dependency between resource groups' `imports`."""

    def __init__(self, rel_paths: list[str], edges: list[str] | None = None) -> None:
        """Init cyclic import error."""
        chain = " -> ".join(rel_paths)
        constraint = (
            "A resource group cannot depend, directly or indirectly, "
            "on a group that depends on it."
        )
        if edges:
            resolution = (
                "Remove or redirect one of these `imports` entries to break the cycle: "
                f"{'; '.join(edges)}. {constraint}"
            )
        else:
            resolution = (
                "Check the `imports` section of the involved manifests and remove the cycle. "
                f"{constraint}"
            )
        super().__init__(
            cause=f"A cyclic dependency was detected between resource groups: {chain}",
            resolution=resolution,
        )


class EngineError(ExplainedError):
    """Represents an error while resolving an engine binary."""


class UnsupportedEnginePlatformError(EngineError):
    """Represents an OS/architecture without official engine releases."""

    def __init__(self, system: str, machine: str) -> None:
        """Init unsupported engine platform error."""
        super().__init__(
            cause=f"No official engine release for `{system}/{machine}`",
            resolution="Set the engine version to `system` and install it manually.",
        )


class EngineDownloadError(EngineError):
    """Represents a failed engine download."""

    def __init__(self, engine_name: str, version: str, reason: str) -> None:
        """Init engine download error."""
        super().__init__(
            cause=f"Unable to download {engine_name} `{version}`: {reason}",
            resolution="Check the version exists and that the release server is reachable.",
        )


class EngineChecksumError(EngineError):
    """Represents an engine archive whose checksum doesn't match the published one."""

    def __init__(self, engine_name: str, version: str) -> None:
        """Init engine checksum error."""
        super().__init__(
            cause=f"Checksum mismatch for {engine_name} `{version}`",
            resolution="Retry the download; if it persists, do not use this binary.",
        )


class EngineNotInstalledError(EngineError):
    """Represents a version that isn't cached locally."""

    def __init__(self, engine_name: str, version: str) -> None:
        """Init engine not installed error."""
        super().__init__(
            cause=f"{engine_name} `{version}` isn't installed in the local cache",
            resolution=(
                f"Run `terranova runtime install {version} --engine {engine_name}` first."
            ),
        )


class EngineInUseError(EngineError):
    """Represents an attempt to remove a cached version still pinned by a manifest."""

    def __init__(self, engine_name: str, version: str) -> None:
        """Init engine in use error."""
        super().__init__(
            cause=f"{engine_name} `{version}` is still pinned by a manifest under the conf dir",
            resolution="Update or remove the manifest(s) pinning it, or pass `--force`.",
        )


class RunbookError(ExplainedError):
    """Represents a runbook error."""


class AmbiguousRunbookError(RunbookError):
    """Represents an ambiguous runbook error."""

    def __init__(self, name: str) -> None:
        """Init ambiguous runbook error."""
        super().__init__(
            cause=f"The runbook name `{name}` is ambiguous`",
            resolution="Ensure the runbook name is unique.",
        )


class MissingRunbookError(RunbookError):
    """Represents a missing runbook error."""

    def __init__(self, name: str) -> None:
        """Init missing runbook error."""
        super().__init__(
            cause=f"The runbook `{name}` isn't defined`",
            resolution="Ensure the runbook is defined.",
        )


class MissingRunbookEnvError(RunbookError):
    """Represents a missing runbook environment variables error."""

    def __init__(self, env_name: str) -> None:
        """Init missing runbook environment variables error."""
        super().__init__(
            cause=f"The environment variable `{env_name}` isn't defined.",
            resolution="Ensure the environment variable is defined before running the runbook.",
        )


class ImportOutputError(ExplainedError):
    """Represents a failure to read an `imports` output from another resource group."""

    def __init__(
        self, rel_path: str, resource: str, importer: str | None = None
    ) -> None:
        """Init import output error."""
        needed_by = f" needed by `{importer}`" if importer else ""
        super().__init__(
            cause=(
                f"The output `{resource}` of resource group `{rel_path}`{needed_by} "
                "could not be read."
            ),
            resolution=f"Run `terranova apply {rel_path}` first, and check the terraform output above.",
        )


class NoOutputsError(ExplainedError):
    """Represents a state without any output, e.g. of a group never applied."""

    def __init__(self, name: str) -> None:
        """Init no outputs error."""
        super().__init__(
            cause=f"The output `{name}` can't be read: the state has no outputs.",
            resolution="Apply the resource group first.",
        )


class SelfImportNotReadyError(RunbookError):
    """Represents a self-import whose output isn't available yet when a runbook runs."""

    def __init__(self, rel_path: str, resource: str) -> None:
        """Init self-import not ready error."""
        super().__init__(
            cause=(
                f"The self-import of `{resource}` from `{rel_path}` has no output "
                "in its current state."
            ),
            resolution=f"Run `terranova apply {rel_path}` first so the output exists.",
        )


class SelfUpdateError(ExplainedError):
    """Represents an error while updating terranova itself."""


class UnsupportedInstallMethodError(SelfUpdateError):
    """Represents an installation `terranova self update` can't replace."""

    def __init__(self, reason: str, resolution: str | None = None) -> None:
        """Init unsupported install method error."""
        super().__init__(
            cause=f"This terranova installation can't update itself: {reason}",
            resolution=resolution
            or (
                "Upgrade terranova with the tool that installed it "
                "(e.g. `uv tool upgrade terranova`), or re-run the install script."
            ),
        )


class SelfUpdateDownloadError(SelfUpdateError):
    """Represents a failed lookup or download of a terranova release."""

    def __init__(self, version: str, reason: str) -> None:
        """Init self update download error."""
        super().__init__(
            cause=f"Unable to download terranova `{version}`: {reason}",
            resolution="Check the version exists and that github.com is reachable.",
        )


class SelfUpdateChecksumError(SelfUpdateError):
    """Represents a release asset whose checksum doesn't match the published one."""

    def __init__(self, version: str, asset_name: str) -> None:
        """Init self update checksum error."""
        super().__init__(
            cause=f"Checksum mismatch for `{asset_name}` of terranova `{version}`",
            resolution="Retry the update; if it persists, do not install this release.",
        )


class SelfUpdatePermissionError(SelfUpdateError):
    """Represents an installation the current user isn't allowed to replace."""

    def __init__(self, path: Path) -> None:
        """Init self update permission error."""
        super().__init__(
            cause=f"No write permission on `{path.as_posix()}`",
            resolution="Re-run the command with `sudo`, or as administrator on Windows.",
        )


class SelfUpdateInstallError(SelfUpdateError):
    """Represents a failure to install a downloaded release."""

    def __init__(self, version: str, reason: str) -> None:
        """Init self update install error."""
        super().__init__(
            cause=f"Unable to install terranova `{version}`: {reason}",
            resolution="Check the output above, or install the release with the install script.",
        )


class MoveError(ExplainedError):
    """Represents an error moving a resource group with `terranova mv`."""


class InvalidMovePathError(MoveError):
    """Represents a `terranova mv` path that isn't a usable resource group path."""

    def __init__(self, path: str, reason: str) -> None:
        """Init invalid move path error."""
        super().__init__(
            cause=f"`{path}` {reason}",
            resolution="Use a path relative to the resources directory, inside it.",
        )


class NotAResourceGroupError(MoveError):
    """Represents a `terranova mv` source that isn't a resource group."""

    def __init__(self, rel_path: str) -> None:
        """Init not a resource group error."""
        super().__init__(
            cause=f"`{rel_path}` isn't a resource group (no `manifest.yml` found)",
            resolution="Give the path of a resource group, relative to the resources directory.",
        )


class DestinationExistsError(MoveError):
    """Represents a `terranova mv` destination that already exists."""

    def __init__(self, rel_path: str) -> None:
        """Init destination exists error."""
        super().__init__(
            cause=f"The destination `{rel_path}` already exists",
            resolution="Choose a destination that doesn't exist yet.",
        )


class NestedResourceGroupError(MoveError):
    """Represents a move that would nest resource groups, or move nested ones along."""

    def __init__(self, cause: str) -> None:
        """Init nested resource group error."""
        super().__init__(
            cause=cause,
            resolution="Move resource groups one at a time, outside of any other group.",
        )


class UninitializedGroupError(MoveError):
    """Represents a `terranova mv` source whose backend isn't initialized."""

    def __init__(self, rel_path: str) -> None:
        """Init uninitialized group error."""
        super().__init__(
            cause=f"`{rel_path}` isn't initialized, so its current backend is unknown",
            resolution=f"Run `terranova init {rel_path}` first.",
        )


class PendingChangesError(MoveError):
    """Represents a `terranova mv` source whose plan isn't a no-op."""

    def __init__(self, rel_path: str, workspaces: list[str]) -> None:
        """Init pending changes error."""
        super().__init__(
            cause=f"`{rel_path}` has pending changes in the workspaces "
            + ", ".join(f"`{workspace}`" for workspace in workspaces)
            + ", so moving it could hide them",
            resolution=f"Apply or revert them first, until `terranova plan {rel_path}` "
            + "reports no changes.",
        )


class IncompleteMoveError(MoveError):
    """Represents a `terranova mv` that failed after the files were moved."""

    def __init__(self, step: str, recovery: list[str]) -> None:
        """Init incomplete move error."""
        super().__init__(
            cause=f"The move stopped while trying to {step}; the resource group is "
            + "only partially moved",
            resolution="Restore the previous layout with:\n    "
            + "\n    ".join(recovery),
        )


class DestinationStateExistsError(MoveError):
    """Represents a `terranova mv` destination location already holding a state."""

    def __init__(self, location: str) -> None:
        """Init destination state exists error (`location` as in "key `a/b`")."""
        super().__init__(
            cause=f"The backend {location} already holds a state, which the move "
            + "would overwrite",
            resolution="Choose another destination, or remove that state first if it's "
            + "really unused.",
        )


class BackendKeyMismatchError(MoveError):
    """Represents a `terranova mv` source whose state isn't where `init` places it."""

    def __init__(self, rel_path: str, attribute: str, key: str, expected: str) -> None:
        """Init backend key mismatch error."""
        super().__init__(
            cause=f"`{rel_path}` was initialized with the backend {attribute} "
            + f"`{key}`, not with `{expected}` (was its directory renamed by hand, or "
            + "its backend block changed?)",
            resolution=f"If its state is at `{key}`, move it to `{expected}` first with "
            + f"`terranova init {rel_path} --migrate-state`, then try again.",
        )


class UnknownBackendError(MoveError):
    """Represents a `terranova mv` source whose recorded backend can't be read."""

    def __init__(self, record: Path) -> None:
        """Init unknown backend error."""
        super().__init__(
            cause=f"The backend recorded by `init` in `{record.as_posix()}` can't be "
            + "read, so the state location can't be checked",
            resolution="Run `terranova init` on the source again.",
        )


class ExternalReferenceError(MoveError):
    """Represents other resource groups referencing files inside a `terranova mv` source."""

    def __init__(self, rel_path: str, files: list[str]) -> None:
        """Init external reference error."""
        super().__init__(
            cause=f"Paths inside `{rel_path}` are referenced from outside of it in: "
            + ", ".join(f"`{file}`" for file in files)
            + "; they would point at nothing once it moved",
            resolution="Keep those files in the shared directory, linked through "
            + "manifest `dependencies`, or remove the references before moving.",
        )


class BrokenAtDestinationError(MoveError):
    """Represents a `terranova mv` refused as the group doesn't work at its destination."""

    def __init__(self, rel_path: str, destination: str, reason: str) -> None:
        """Init broken at destination error."""
        super().__init__(
            cause=f"`{rel_path}` doesn't work from `{destination}`: {reason}. "
            + "Everything was put back as it was",
            resolution="Fix the paths terraform reported above, e.g. share those files "
            + "through manifest `dependencies` (linked again on move), or choose a "
            + "destination where they still resolve.",
        )


class BrokenLinkError(MoveError):
    """Represents symbolic links of a `terranova mv` source the move would break."""

    def __init__(self, rel_path: str, links: list[str]) -> None:
        """Init broken link error."""
        super().__init__(
            cause=f"`{rel_path}` has symbolic links which would be broken at the "
            + "destination: "
            + ", ".join(f"`{link}`" for link in links),
            resolution="Declare them as manifest `dependencies` (linked again on move), "
            + "or remove them before moving and create them again after.",
        )


class RelativeReferenceError(MoveError):
    """Represents runbooks of a `terranova mv` source with a `..` path the move breaks."""

    def __init__(self, rel_path: str, files: list[str]) -> None:
        """Init relative reference error."""
        super().__init__(
            cause=f"The runbooks of `{rel_path}` reference paths outside of it with "
            + "`../` in: "
            + ", ".join(f"`{file}`" for file in files)
            + "; they would point elsewhere from the destination",
            resolution="Share those files through manifest `dependencies` (linked again "
            + "on move), or move to a destination with the same parent directory.",
        )
