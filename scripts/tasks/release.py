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
import hashlib
import os
import re
import sys
from pathlib import Path
from typing import Final

from proclet import ErrorReturnCode

from scripts.binds.gh import Gh
from scripts.binds.git import Git
from scripts.binds.uv import Uv

PYPROJECT_PATH: Final[Path] = Path("pyproject.toml")
TERRANOVA_INIT_PATH: Final[Path] = Path("./src/terranova/__init__.py")
DISTRIBUTIONS_NFPM_AMD64_PATH: Final[Path] = Path(
    "distributions/packages/nfpm.amd64.yaml"
)
DISTRIBUTIONS_NFPM_ARM64_PATH: Final[Path] = Path(
    "distributions/packages/nfpm.arm64.yaml"
)
CHECKSUMS_PATH: Final[Path] = Path("dist") / "SHA256SUMS"


def __update_file_version(file_path: Path, pattern: str, replacement: str) -> None:
    """Substitute the version in a file matching a regex pattern."""
    try:
        data = file_path.read_text()
    except Exception:
        print(
            f"The `{file_path.as_posix()}` can't be read",
            file=sys.stderr,
        )
        raise

    data = re.sub(pattern, replacement, data, count=1)
    try:
        file_path.write_text(data)
    except Exception:
        print(
            f"The `{file_path.as_posix()}` file can't be written",
            file=sys.stderr,
        )
        raise


def __set_version(version: str) -> None:
    """Update version in __init__.py, pyproject.toml and the nfpm package configs."""
    # Update app version
    __update_file_version(
        TERRANOVA_INIT_PATH, r"__version__ = \"(.*)\"", f'__version__ = "{version}"'
    )

    # Update project version
    __update_file_version(
        PYPROJECT_PATH, r"version = \"(.+)\"", f'version = "{version}"'
    )

    # Update nfpm package versions
    __update_file_version(
        DISTRIBUTIONS_NFPM_AMD64_PATH, r"version: \"(.+)\"", f'version: "{version}"'
    )
    __update_file_version(
        DISTRIBUTIONS_NFPM_ARM64_PATH, r"version: \"(.+)\"", f'version: "{version}"'
    )


def __write_checksums(assets: list[Path]) -> Path:
    """Write a `sha256sum`-compatible `SHA256SUMS` file covering `assets`."""
    lines = [
        f"{hashlib.sha256(asset.read_bytes()).hexdigest()}  {asset.name}\n"
        for asset in sorted(assets, key=lambda path: path.name)
    ]
    CHECKSUMS_PATH.write_text("".join(lines))
    return CHECKSUMS_PATH


def pre() -> None:
    """Create a release branch and PR to prepare for release."""
    # Ensure we have inputs
    release_version = os.getenv("RELEASE_VERSION")
    if not release_version:
        return print(
            "You must define `RELEASE_VERSION` environment variable.", file=sys.stderr
        )
    if not re.match(r"(\d){1,2}\.(\d){1,2}\.(\d){1,2}", release_version):
        return print(
            "The `RELEASE_VERSION` should match semver format.", file=sys.stderr
        )

    # Create a new branch
    # TODO: if you change the branch_name, please update the
    #       condition at .github/workflows/ci.yml
    branch_name = f"feat/pre-release-v{release_version}"
    git = Git()
    git.checkout_new_branch(branch_name)

    # Update all files
    __set_version(release_version)

    # Push release branch
    git.add_all()
    git.commit(f"release: terranova v{release_version}", no_verify=True)
    git.push("origin", branch_name)

    # Create a PR
    Gh().pr_create(base="main", head=branch_name)


def run() -> None:
    """Create a release tag and GitHub release with the built assets."""
    # Read project version
    release_version = Uv().project_version()

    # Create the release tag
    try:
        git = Git()
        git.tag(release_version)
        git.push("origin", release_version)
    except ErrorReturnCode:
        return print(
            f"The release `v{release_version}` already exists.", file=sys.stderr
        )

    # Create the release
    files = [file for file in Path("dist").glob("./terranova*") if file.is_file()]
    # Verified by `terranova self update` before installing an asset.
    files.append(__write_checksums(files))
    assets = [file.absolute().as_posix() for file in files]
    Gh().release_create(release_version, f"terranova v{release_version}", assets)


def post() -> None:
    """Prepare for the next development iteration after release."""
    # Ensure we have inputs
    next_version = os.getenv("NEXT_VERSION")
    if not next_version:
        return print(
            "You must define `NEXT_VERSION` environment variable", file=sys.stderr
        )
    if not re.match(r"(\d){1,2}\.(\d){1,2}\.(\d){1,2}-dev", next_version):
        return print("The `NEXT_VERSION` should match semver format.", file=sys.stderr)

    # Create a new branch
    # TODO: if you change the branch_name, please update the
    #       condition at .github/workflows/ci.yml
    branch_name = f"feat/post-release-v{next_version}"
    git = Git()
    git.checkout_new_branch(branch_name)

    # Update all files
    __set_version(next_version)

    # Push changes
    git.add_all()
    git.commit("chore: prepare for next iteration", no_verify=True)
    git.push("origin", branch_name)

    # Create a PR
    Gh().pr_create(base="main", head=branch_name)
