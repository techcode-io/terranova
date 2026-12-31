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
import io
import os
import re
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NoReturn, dataclass_transform, override

from click.exceptions import Exit
from rich.console import Console, RenderableType
from rich.text import Text
from rich.theme import Theme
from serde import disabled, field
from serde import serde as inner_serde

from terranova.exceptions import ExplainedError


@dataclass_transform(field_specifiers=(field,))
def serde[T](cls: type[T]) -> type[T]:
    """Shorthand for serde with type check disabled."""
    return inner_serde(cls, type_check=disabled)  # ty: ignore[invalid-explicit-return]


def int_or_default(value: object, default: int) -> int:
    """Coerce an untyped value (e.g. from `json.loads()`) to `int`, or `default`."""
    return value if isinstance(value, int) else default


def str_or_none(value: object) -> str | None:
    """Coerce an untyped value (e.g. from `json.loads()`) to `str`, or `None`."""
    return value if isinstance(value, str) else None


# Detected once here so the platform-specific behavior has a single, easily patched source
IS_WINDOWS: Final[bool] = sys.platform == "win32"


# Variables Windows processes need to initialise (sockets, DNS, temp files, executable lookup);
# without them terraform or a python entrypoint fails to start. `HOME` has no meaning there,
# `USERPROFILE` replaces it.
WINDOWS_INHERIT_ENV_VARS: tuple[str, ...] = (
    "APPDATA",
    "COMSPEC",
    "LOCALAPPDATA",
    "PATHEXT",
    "PROGRAMDATA",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERPROFILE",
)


def platform_env_vars() -> dict[str, str]:
    """Variables a child process needs to start on this OS, taken from the current one."""
    if not IS_WINDOWS:
        return {}
    return {
        k: v for k in WINDOWS_INHERIT_ENV_VARS if (v := os.environ.get(k)) is not None
    }


class Constants:
    """All constants"""

    ENCODING_UTF_8: Final[str] = "utf-8"
    FILE_MODE_READ: Final[str] = "r"
    MANIFEST_FILE_NAME: Final[str] = "manifest.yml"


class Log(ABC):
    """Interface for logging an action/success/failure using a common pattern."""

    @property
    @abstractmethod
    def console(self) -> Console:
        """Console used for standard output (e.g. to host a live display)."""

    @abstractmethod
    def action(self, msg: object) -> None:
        """Log an action."""

    @abstractmethod
    def success(self, msg: object) -> None:
        """Log a success."""

    @abstractmethod
    def warning(self, msgs: str | list[str]) -> None:
        """Log a warning."""

    @abstractmethod
    def failure(self, msgs: str | list[str], err: Exception | None = None) -> None:
        """Log a failure."""

    @abstractmethod
    def render(self, renderable: RenderableType, err: bool = False) -> None:
        """Render any `rich` component (table, panel, text...)."""

    def fatal(
        self, msgs: str | list[str], err: Exception | None = None, raise_exit: int = 1
    ) -> NoReturn:
        """Log a failure and exit."""
        self.failure(msgs, err)
        raise Exit(code=raise_exit)


# Every style used by terranova's terminal output, so the look is tuned in one place
THEME: Final[Theme] = Theme(
    {
        "tn.action": "bold cyan",
        "tn.success": "bold green",
        "tn.failure": "bold red",
        "tn.gutter": "red",
        "tn.label": "bold",
        "tn.code": "cyan",
        "tn.muted": "dim",
    }
)

# `inline code` spans in messages; backticks stay so plain-text logs keep the delimiters
_CODE_SPAN: Final[re.Pattern[str]] = re.compile(r"`([^`]+)`")


def styled(msg: object, style: str = "") -> Text:
    """
    Turn a message into `rich` text, highlighting its `inline code` spans.

    Messages are never parsed as `rich` markup: paths, terraform diagnostics and
    error details may hold square brackets that would be swallowed otherwise.
    """
    text = Text(style=style)
    raw = str(msg)
    pos = 0
    for match in _CODE_SPAN.finditer(raw):
        text.append(raw[pos : match.start()])
        text.append("`", style="tn.muted")
        text.append(match.group(1), style="tn.code")
        text.append("`", style="tn.muted")
        pos = match.end()
    text.append(raw[pos:])
    return text


def _new_console(stderr: bool = False) -> Console:
    """
    Create a console that survives redirected output on Windows.

    A piped or redirected stream there defaults to the ANSI code page, which cannot encode
    the `▸`, `✔` and `✘` markers, and `rich` would still take its legacy Windows renderer
    for it. Both are only needed for a real terminal, so switch them off for anything else.
    """
    stream = sys.stderr if stderr else sys.stdout
    legacy_windows: bool | None = None
    if IS_WINDOWS and not stream.isatty():
        legacy_windows = False
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    return Console(stderr=stderr, legacy_windows=legacy_windows, theme=THEME)


class ConsoleLog(Log):
    """`Log` implementation backed by a pair of `rich` consoles."""

    def __init__(self, debug: bool = False) -> None:
        """Init console log."""
        self.__console = _new_console()
        self.__err_console = _new_console(stderr=True)
        self.__debug = debug

    def configure(self, debug: bool) -> None:
        """Set debug mode (prints tracebacks on failure)."""
        self.__debug = debug

    @property
    @override
    def console(self) -> Console:
        """Console used for standard output."""
        return self.__console

    @override
    def action(self, msg: object) -> None:
        """Log an action."""
        self.__console.print(Text.assemble(("▸ ", "tn.action"), styled(msg)))

    @override
    def success(self, msg: object) -> None:
        """Log a success."""
        self.__console.print(
            Text.assemble(("✔ ", "tn.success"), styled(f"Succeeded to {msg}"))
        )

    @override
    def render(self, renderable: RenderableType, err: bool = False) -> None:
        """Render any `rich` component to stdout (or stderr if `err`)."""
        if err:
            self.__err_console.print(renderable)
        else:
            self.__console.print(renderable)

    @override
    def warning(self, msgs: str | list[str]) -> None:
        """Log a warning."""
        if not isinstance(msgs, list):
            msgs = [msgs]
        self.__err_console.print(f"[yellow]![/yellow] {msgs[0]!s}")
        for msg in msgs[1:]:
            self.__err_console.print(f"  {msg!s}")

    @override
    def failure(self, msgs: str | list[str], err: Exception | None = None) -> None:
        """
        Log a failure.

        The headline is followed by its details, each hung off a red gutter so a
        multi-line failure reads as one block even when interleaved with other output.
        """
        err_console = self.__err_console
        if self.__debug and err:
            # There's a traceback only while an exception is being handled
            if sys.exc_info()[0] is not None:
                err_console.print_exception()
            err_console.print(err)
        if not isinstance(msgs, list):
            msgs = [msgs]
        err_console.print(
            Text.assemble(
                ("✘ ", "tn.failure"),
                styled(f"Failed to {msgs[0]!s}", style="bold"),
            )
        )

        details: list[Text] = [styled(msg) for msg in msgs[1:]]
        if err:
            if isinstance(err, ExplainedError):
                details.append(self.__labelled("Cause", err.cause))
                if err.resolution:
                    details.append(self.__labelled("Resolution", err.resolution))
            else:
                details.append(self.__labelled("Details", err))
        for detail in details:
            for line in detail.split("\n"):
                # An indented line is a command to paste: never wrap it
                err_console.print(
                    Text.assemble(("│ ", "tn.gutter"), line),
                    soft_wrap=line.plain.startswith("    "),
                )

    @staticmethod
    def __labelled(label: str, value: object) -> Text:
        return Text.assemble((f"{label}: ", "tn.label"), styled(value))


@dataclass(frozen=True)
class AppContext:
    """
    Immutable per-invocation application context, attached to the Click context as `ctx.obj`.

    Only Click command handlers read it; everything below them receives
    explicit arguments (paths, flags).
    """

    conf_dir: Path
    verbose: bool = False

    @property
    def resources_dir(self) -> Path:
        """Returns resources directory path."""
        return self.conf_dir / "resources"

    @property
    def shared_dir(self) -> Path:
        """Returns shared directory path."""
        return self.conf_dir / "shared"

    @property
    def terraform_shared_dir(self) -> Path:
        """Returns terraform shared directory path."""
        return self.conf_dir / ".terraform"

    @property
    def terraform_shared_states_dir(self) -> Path:
        """Returns terraform shared states directory path."""
        return self.terraform_shared_dir / "states"

    @property
    def terraform_shared_plugin_cache_dir(self) -> Path:
        """Returns terraform shared plugin cache directory path."""
        return self.terraform_shared_dir / "plugin-cache"


log: Final[ConsoleLog] = ConsoleLog()
