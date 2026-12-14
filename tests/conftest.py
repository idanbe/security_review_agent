"""Shared test fixtures."""

import pytest

from state import AgentState
from workspace import WorkspaceReader


@pytest.fixture
def ws(tmp_path):
    """A workspace with a 10-line app.py and a sibling folder outside it."""
    root = tmp_path / "ws"
    root.mkdir()
    (root / "app.py").write_text("".join(f"line {n}\n" for n in range(1, 11)))
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text("root:x:0:0\n")
    return root


@pytest.fixture
def reader(ws):
    return WorkspaceReader(ws)


@pytest.fixture
def state():
    """State after the agent listed '.' and read app.py lines 1-10 as tool-1."""
    s = AgentState.new()
    s.status = "running"
    s.listed_dirs.append(".")
    s.reads.append({"read_id": "tool-1", "path": "app.py", "start_line": 1, "end_line": 10})
    return s
