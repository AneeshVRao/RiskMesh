"""Make `pytest` run the script-style test files (audit RM-M7).

Each tests/test_*.py is a runnable script whose main() builds its own
inputs (config, generated data, a temporary pipeline run) and calls its
checks in order. pytest used to collect the check functions directly and
fail 42 of 43 with "fixture not found". Instead, each file is collected as
ONE test that imports the module and requires main() to return 0.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


class ScriptMain(pytest.Item):
    def runtest(self) -> None:
        spec = importlib.util.spec_from_file_location(self.path.stem, self.path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        rc = module.main()
        if rc not in (0, None):
            raise AssertionError(f"{self.path.name} main() returned {rc}")

    def reportinfo(self):
        return self.path, 0, f"{self.path.name}::main"


class ScriptFile(pytest.File):
    def collect(self):
        yield ScriptMain.from_parent(self, name="main")


def pytest_collect_file(parent, file_path: Path):
    if (file_path.suffix == ".py" and file_path.name.startswith("test_")
            and file_path.parent.name == "tests"):
        return ScriptFile.from_parent(parent, path=file_path)
    return None
