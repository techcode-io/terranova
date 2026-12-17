import pytest

from terranova.ui import ParallelProgress


def _final_status_line(out: str) -> str:
    return next(line for line in out.splitlines() if "/" in line and "━" in line)


class TestParallelProgress:
    def test_all_succeeded_ends_done(self, capsys: pytest.CaptureFixture[str]) -> None:
        with ParallelProgress(total=2) as ui:
            for path in ("a", "b"):
                ui.start(path)
                ui.finish(path, succeeded=True)
        line = _final_status_line(capsys.readouterr().out)
        assert "✔ Done" in line
        assert "2/2" in line

    def test_fail_fast_with_skipped_waves_ends_failed(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Later waves never run, so the overall task never reaches its total."""
        with ParallelProgress(total=3) as ui:
            ui.start("a")
            ui.finish("a", succeeded=False)
        out = capsys.readouterr().out
        assert "failed: a" in out
        line = _final_status_line(out)
        assert "✘ Failed (1)" in line
        assert "1/3" in line

    def test_interrupted_without_failure_ends_stopped(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with ParallelProgress(total=2) as ui:
            ui.start("a")
            ui.finish("a", succeeded=True)
        assert "■ Stopped" in _final_status_line(capsys.readouterr().out)

    def test_no_tasks_ends_done(self, capsys: pytest.CaptureFixture[str]) -> None:
        with ParallelProgress(total=0):
            pass
        assert "✔ Done" in _final_status_line(capsys.readouterr().out)

    def test_tree_branches_close_on_last_running_row(self) -> None:
        with ParallelProgress(total=3) as ui:
            for path in ("a", "b", "c"):
                ui.start(path)
            ui.finish("c", succeeded=True)  # last row leaves: `b` must close the tree
            ui.finish("a", succeeded=True)  # first row leaves: `b` stays closed
            assert ui.branches() == {"b": "└"}
            ui.start("d")
            assert ui.branches() == {"b": "├", "d": "└"}
