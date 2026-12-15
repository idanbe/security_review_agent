"""The reviewed repository is read-only and nothing outside it can be read."""

import os

import pytest

from workspace import PathDenied, ToolFailed, WorkspaceReader


def test_paths_outside_the_workspace_are_denied(ws, reader):
    os.symlink("../outside/secret.txt", ws / "link_out")
    os.symlink("../outside", ws / "dir_out")
    for path in ("/etc/passwd", "~/.ssh/id_rsa", "../outside/secret.txt", "x/../../outside/secret.txt",
                 "link_out", "dir_out/secret.txt", "a\x00b", ""):
        with pytest.raises(PathDenied):
            reader.read_file(path)
    for path in ("..", "dir_out"):
        with pytest.raises(PathDenied):
            reader.list_dir(path)


def test_symlinks_inside_are_not_followed_and_paths_name_the_real_file(ws, reader):
    os.symlink("app.py", ws / "link_in")
    (ws / "sub").mkdir()
    types = {entry["name"]: entry["type"] for entry in reader.list_dir(".")["entries"]}
    assert types == {"app.py": "file", "link_in": "symlink", "sub": "dir"}
    with pytest.raises(ToolFailed, match="symlink_not_followed"):
        reader.read_file("link_in")
    # link/../x.py is deep/x.py on disk: a citation must not be able to pass it off as x.py
    (ws / "deep" / "dir").mkdir(parents=True)
    os.symlink("deep/dir", ws / "link")
    assert reader.canonical("link/../x.py") == "deep/x.py"


def test_read_returns_only_the_lines_that_exist_up_to_the_cap(ws, reader):
    tail = reader.read_file("app.py", 9, 999)
    assert (tail["end_line"], tail["lines"]) == (10, ["line 9", "line 10"]) and tail["truncated"] is False
    capped = WorkspaceReader(ws, max_lines_per_read=4).read_file("app.py")
    assert capped["end_line"] == 4 and len(capped["lines"]) == 4 and capped["truncated"] is True
    (ws / "bin.dat").write_bytes(b"\x00\x01")
    for path, reason in (("bin.dat", "binary_file"), ("nope.py", "not_found")):
        with pytest.raises(ToolFailed, match=reason):
            reader.read_file(path)
