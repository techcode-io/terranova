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
"""Terminal rendering for terranova. Keep presentation concerns here, out of
orchestration/execution logic (e.g. `terranova.executor`)."""

from types import TracebackType
from typing import Self, override

from rich.console import Group, RenderableType
from rich.live import Live
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    Task,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text

from terranova.utils import log


class _StatusColumn(SpinnerColumn):
    """Spinner that switches to a final marker once the run is over."""

    def __init__(self) -> None:
        super().__init__(style="tn.action")
        self.final: Text | None = None

    @override
    def render(self, task: Task) -> RenderableType:
        return self.final if self.final is not None else super().render(task)


class ParallelProgress:
    """
    Live status display for the parallel executor.

    Scales to a large number of resource groups by design: only currently
    *running* projects get their own row - bounded by `--group-concurrency`,
    not by the total number of resource groups - and a single overall row
    tracks the aggregate `completed/total` count. Rows disappear once a
    project finishes rather than piling up, and only failures are printed
    individually; successes are reflected in the overall count instead of
    one line per project.

    Renders as:

        ⠋ Running  ━━━━━━━━━━━╸━━━━━━━━━━━━━  4/10  0:00:12
          ├ ⠙ aws/network                         0:00:03
          └ ⠙ aws/compute                         0:00:01
    """

    def __init__(self, total: int) -> None:
        """Init the status UI for `total` resource groups."""
        self.__bar = BarColumn(
            bar_width=None,
            complete_style="cyan",
            finished_style="green",
        )
        self.__status = _StatusColumn()
        self.__overall = Progress(
            self.__status,
            TextColumn("[bold]{task.description}"),
            self.__bar,
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=log.console,
            expand=True,
        )
        self.__running = Progress(
            TextColumn("  [tn.muted]{task.fields[branch]}"),
            SpinnerColumn(style="tn.action"),
            TextColumn("{task.description}", markup=False),
            TimeElapsedColumn(),
            console=log.console,
        )
        self.__live = Live(
            Group(self.__overall, self.__running),
            console=log.console,
            refresh_per_second=10,
        )
        self.__failed = 0
        self.__overall_id: TaskID = self.__overall.add_task("Running", total=total)
        self.__running_ids: dict[str, TaskID] = {}

    def __enter__(self) -> Self:
        self.__live.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        # Decided from the counts: rich never marks a `total=0` task finished, and
        # a fail-fast run skips later waves, so the overall task may never finish
        task = self.__overall.tasks[0]
        if self.__failed:
            description = f"Failed ({self.__failed})"
            self.__status.final = Text("✘", "tn.failure")
        elif task.total is not None and task.completed < task.total:
            description = "Stopped"
            self.__status.final = Text("■", "yellow")
        else:
            description = "Done"
            self.__status.final = Text("✔", "tn.success")
        self.__overall.update(self.__overall_id, description=description)
        self.__overall.stop_task(self.__overall_id)
        self.__live.__exit__(exc_type, exc_val, exc_tb)

    def __last_running(self) -> TaskID | None:
        return next(reversed(self.__running_ids.values()), None)

    def start(self, rel_path: str) -> None:
        """Mark a project as running - adds its row to the live display."""
        # Only the previous last row changes branch: each call stays O(1),
        # even when a whole wave of projects is submitted at once
        previous_last = self.__last_running()
        if previous_last is not None:
            self.__running.update(previous_last, branch="├")
        task_id = self.__running.add_task(rel_path, total=None, branch="└")
        self.__running_ids[rel_path] = task_id

    def finish(self, rel_path: str, succeeded: bool) -> None:
        """
        Mark a project as finished.

        Removes its row (rather than leaving it behind) and advances the
        overall count. Only failures print a standalone line - successes
        would just be noise at scale, and are already reflected in the
        overall count.
        """
        task_id = self.__running_ids.pop(rel_path, None)
        if task_id is not None:
            self.__running.remove_task(task_id)
            # Closing the tree only matters if the removed row was the last one
            last = self.__last_running()
            if last is not None:
                self.__running.update(last, branch="└")
        self.__overall.advance(self.__overall_id)
        if not succeeded:
            self.__failed += 1
            self.__bar.complete_style = self.__bar.finished_style = "red"
            self.print(
                Text.assemble(("✘ ", "tn.failure"), ("failed: ", "bold"), rel_path)
            )

    def branches(self) -> dict[str, str]:
        """Tree branch drawn in front of each running project's row."""
        branches: dict[TaskID, object] = {
            task.id: task.fields["branch"] for task in self.__running.tasks
        }
        return {
            path: str(branches[task_id]) for path, task_id in self.__running_ids.items()
        }

    def print(self, message: str | Text) -> None:
        """Print a message above the live status display."""
        self.__live.console.print(message)
