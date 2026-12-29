#!/usr/bin/env python3
"""
A fake `terraform`, installed on the `PATH` of the tests by `fake_terraform_bin`.

It runs on its own, standard library only, driven by two files named in the
environment:

- `TERRANOVA_TEST_CONFIG`: what to answer, set through `FakeTerraform`.
- `TERRANOVA_TEST_CAPTURE`: what it was called with, read back by
  `FakeTerraform` (the last call, plus every call in `<capture>.calls`).
"""

from __future__ import annotations

import base64
import json
import os
import sys
from typing import cast

_VALID_REPORT: dict[str, object] = {
    "valid": True,
    "error_count": 0,
    "warning_count": 0,
    "diagnostics": [],
}
_INVALID_REPORT: dict[str, object] = {
    "valid": False,
    "error_count": 1,
    "warning_count": 0,
    "diagnostics": [{"severity": "error", "summary": "fake validation error"}],
}


def record_call(capture_path: str, args: list[str]) -> None:
    """Record the call: alone (the last one), then after the previous ones."""
    with open(capture_path, "w") as capture:
        json.dump({"argv": args, "env": dict(os.environ)}, capture)
    call = {
        "argv": args,
        "cwd": os.getcwd(),
        "workspace": os.environ.get("TF_WORKSPACE"),
    }
    with open(f"{capture_path}.calls", "a") as calls:
        _ = calls.write(json.dumps(call) + "\n")


def load_config(config_path: str) -> dict[str, object]:
    """The answers configured by the test, none by default."""
    if not os.path.exists(config_path):
        return {}
    with open(config_path) as config:
        return cast("dict[str, object]", json.load(config))


def take_next(config: dict[str, object], key: str) -> object | None:
    """Pop the next answer of a per-call list (`exit_codes`, `stdouts`), if any."""
    answers = cast("list[object] | None", config.get(key))
    return answers.pop(0) if answers else None


def answer(config: dict[str, object], args: list[str]) -> tuple[int, str]:
    """
    The exit code and the output of this call.

    From the most specific to the least: the next of the per-call lists
    (`exit_codes`, `stdouts`, where `None` means "no override"), then
    `state_pull` for `state pull`, then `exit_code` and `stdout`, then a
    `validate -json` report matching the exit code.
    """
    exit_code = cast("int", config.get("exit_code", 0))
    stdout = cast("str", config.get("stdout", ""))
    if args[:2] == ["state", "pull"] and "state_pull" in config:
        stdout = cast("str", config["state_pull"])

    next_exit_code = take_next(config, "exit_codes")
    if next_exit_code is not None:
        exit_code = cast("int", next_exit_code)
    next_stdout = take_next(config, "stdouts")
    if next_stdout is not None:
        stdout = cast("str", next_stdout)

    if not stdout and "validate" in args and "-json" in args:
        stdout = json.dumps(_VALID_REPORT if exit_code == 0 else _INVALID_REPORT)
    return exit_code, stdout


def write_plan_file(config: dict[str, object], args: list[str]) -> None:
    """Write the configured plan file, as `terraform plan -out=<path>` does."""
    content = config.get("out_bytes_b64")
    if not content:
        return
    for arg in args:
        if arg.startswith("-out="):
            with open(arg.removeprefix("-out="), "wb") as plan:
                _ = plan.write(base64.b64decode(cast("str", content)))


def main() -> int:
    """Answer one call."""
    args = sys.argv[1:]
    config_path = os.environ["TERRANOVA_TEST_CONFIG"]
    record_call(os.environ["TERRANOVA_TEST_CAPTURE"], args)

    config = load_config(config_path)
    write_plan_file(config, args)
    exit_code, stdout = answer(config, args)
    if "exit_codes" in config or "stdouts" in config:
        # Save what's left of the per-call lists for the next call
        with open(config_path, "w") as saved:
            json.dump(config, saved)

    _ = sys.stdout.write(stdout)
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
