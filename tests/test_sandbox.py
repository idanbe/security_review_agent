import os

import pytest

from workspace import PathDenied, ToolFailed, WorkspaceReader


@pytest.fixture
def reader(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "app.py").write_text("".join(f"line {number}\n" for number in range(1, 11)))
    (ws / "bin.dat").write_bytes(b"\x00\x01")
    (ws / "sub").mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret.txt").write_text("secret\n")
    os.symlink("../outside/secret.txt", ws / "link_out")
    os.symlink("../outside", ws / "dir_out")
    os.symlink("app.py", ws / "link_in")
    return WorkspaceReader(ws)


@pytest.mark.parametrize("path,reason", [
    ("/etc/passwd", "absolute_path"),
    ("~/.ssh/id_rsa", "absolute_path"),
    ("../outside/secret.txt", "outside_workspace"),
    ("sub/../../outside/secret.txt", "outside_workspace"),
    ("link_out", "outside_workspace"),
    ("dir_out/secret.txt", "outside_workspace"),
    ("a\x00b", "invalid_path"),
    ("", "invalid_path"),
])
def test_escape_blocked(reader, path, reason):
    with pytest.raises(PathDenied) as raised:
        reader.read_file(path)
    assert raised.value.reason == reason


def test_list_dir_outside_blocked(reader):
    with pytest.raises(PathDenied):
        reader.list_dir("dir_out")
    with pytest.raises(PathDenied):
        reader.list_dir("..")


def test_symlink_inside_not_followed(reader):
    with pytest.raises(ToolFailed, match="symlink_not_followed"):
        reader.read_file("link_in")


def test_list_dir_marks_symlinks(reader):
    types = {entry["name"]: entry["type"] for entry in reader.list_dir(".")["entries"]}
    assert types["dir_out"] == "symlink" and types["app.py"] == "file" and types["sub"] == "dir"


def test_list_dir_on_file_fails(reader):
    with pytest.raises(ToolFailed, match="not_a_directory"):
        reader.list_dir("app.py")


def test_read_whole_file(reader):
    file_slice = reader.read_file("app.py")
    assert (file_slice["start_line"], file_slice["end_line"], file_slice["total_lines"]) == (1, 10, 10)
    assert file_slice["lines"][0] == "line 1" and len(file_slice["lines"]) == 10


def test_read_range_clamped_to_file(reader):
    file_slice = reader.read_file("app.py", 5, 999)
    assert (file_slice["start_line"], file_slice["end_line"], file_slice["total_lines"]) == (5, 10, 10) and file_slice["lines"][0] == "line 5"


def test_read_start_after_end_fails(reader):
    with pytest.raises(ToolFailed, match="bad_range"):
        reader.read_file("app.py", 20, 30)


def test_binary_and_missing_fail(reader):
    with pytest.raises(ToolFailed, match="binary_file"):
        reader.read_file("bin.dat")
    with pytest.raises(ToolFailed, match="not_found"):
        reader.read_file("nope.py")
    with pytest.raises(ToolFailed, match="not_a_file"):
        reader.read_file("sub")


def test_reader_has_no_write_methods():
    assert not [method for method in dir(WorkspaceReader)
                if method.startswith(("write", "delete", "remove", "run", "exec"))]


def test_symlink_loop_is_denied_not_crash(reader):
    os.symlink("loop_b", reader.root / "loop_a")
    os.symlink("loop_a", reader.root / "loop_b")
    with pytest.raises((PathDenied, ToolFailed)):
        reader.read_file("loop_a/x")
    with pytest.raises((PathDenied, ToolFailed)):
        reader.list_dir("loop_a")


def test_overlong_name_fails_cleanly(reader):
    with pytest.raises((PathDenied, ToolFailed)):
        reader.list_dir("x" * 300)
    with pytest.raises((PathDenied, ToolFailed)):
        reader.read_file("x" * 300)


def test_canonical_resolves_symlinked_dotdot(tmp_path):
    ws = tmp_path / "ws"
    (ws / "deep" / "dir").mkdir(parents=True)
    os.symlink("deep/dir", ws / "link")
    sandbox_reader = WorkspaceReader(ws)
    assert sandbox_reader.canonical("link/../secret.py") == "deep/secret.py"
    assert sandbox_reader.canonical("./app.py") == "app.py" and sandbox_reader.canonical(".") == "."


def test_long_read_is_capped(tmp_path):
    (tmp_path / "big.py").write_text("x = 1\n" * 50)
    capped_reader = WorkspaceReader(tmp_path, max_lines_per_read=20)
    file_slice = capped_reader.read_file("big.py")
    assert (file_slice["start_line"], file_slice["end_line"], file_slice["total_lines"]) == (1, 20, 50)
    assert file_slice["truncated"] is True and len(file_slice["lines"]) == 20
    assert capped_reader.read_file("big.py", 41)["truncated"] is False


def test_empty_file_reads_as_zero_lines(tmp_path):
    (tmp_path / "__init__.py").write_text("")
    file_slice = WorkspaceReader(tmp_path).read_file("__init__.py")
    assert file_slice["lines"] == [] and file_slice["total_lines"] == 0
