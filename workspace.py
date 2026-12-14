"""
WorkspaceReader - the only door to the repository

List and read only. There is no write, delete or run method: the repository is never changed.
Every path goes through resolve(), which keeps it inside the repository, and symlinks are never followed.

Run: uv run workspace.py
"""

import errno
import os
import stat
from pathlib import Path

from config import MAX_LINES_PER_READ

# A file whose first 8 KB contain a zero byte is treated as binary and not read: text almost never
# has one, while images, archives and compiled files almost always do (git uses the same test).
# Reading binary data would fill the LLM's context with garbage. Known misses: UTF-16 text is
# refused, and a binary file with no zero byte in its first 8 KB is read as replacement characters.
BINARY_SNIFF_BYTES = 8192


class PathDenied(Exception):
    """The path's real path is outside the workspace, or the path is malformed."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ToolFailed(Exception):
    """The path is inside the workspace but can't be listed or read."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class WorkspaceReader:
    def __init__(self, root: Path, max_lines_per_read: int = MAX_LINES_PER_READ):
        self.root = Path(root).resolve()
        self.max_lines_per_read = max_lines_per_read

    def resolve(self, relative_path: str) -> Path:
        """Deny absolute paths, `..` escapes and symlinks pointing out of the repository."""
        if not isinstance(relative_path, str) or relative_path == "" or "\x00" in relative_path:
            raise PathDenied("invalid_path")
        if os.path.isabs(relative_path) or relative_path.startswith("~"):
            raise PathDenied("absolute_path")
        try:
            real_path = (self.root / relative_path).resolve()
        except (RuntimeError, OSError, ValueError):  # symlink loop, name too long, ...
            raise PathDenied("invalid_path")
        if not real_path.is_relative_to(self.root):
            raise PathDenied("outside_workspace")
        return real_path

    def canonical(self, relative_path: str) -> str:
        """The real path relative to the root: one name per file for reads, citations and checks."""
        return str(self.resolve(relative_path).relative_to(self.root))

    def list_dir(self, relative_path: str) -> dict:
        self.resolve(relative_path)
        directory = self.root / relative_path
        try:
            if directory.is_symlink():
                raise ToolFailed("symlink_not_followed")
            if not directory.exists():
                raise ToolFailed("not_found")
            if not directory.is_dir():
                raise ToolFailed("not_a_directory")
            with os.scandir(directory) as directory_entries:
                entries = [{"name": entry.name, "type": _entry_type(entry)} for entry in directory_entries]
        except OSError:
            raise ToolFailed("unreadable")
        return {"path": relative_path, "entries": sorted(entries, key=lambda entry: entry["name"])}

    def read_file(self, relative_path: str, start_line: int = 1, end_line: int | None = None) -> dict:
        self.resolve(relative_path)
        data = _read_bytes_no_follow(self.root / relative_path)
        if b"\x00" in data[:BINARY_SNIFF_BYTES]:
            raise ToolFailed("binary_file")
        lines = data.decode("utf-8", errors="replace").splitlines()
        total_lines = len(lines)
        first_line = max(1, start_line)
        last_line = total_lines if end_line is None else min(end_line, total_lines)
        if first_line > last_line and total_lines > 0:
            raise ToolFailed("bad_range")
        capped_last_line = min(last_line, first_line + self.max_lines_per_read - 1)
        return {"path": relative_path, "start_line": first_line, "end_line": capped_last_line,
                "total_lines": total_lines, "truncated": capped_last_line < last_line,
                "lines": lines[first_line - 1:capped_last_line]}


def _read_bytes_no_follow(path: Path) -> bytes:
    # O_NOFOLLOW: a symlink as the last path part is refused, never followed.
    # O_NONBLOCK: a FIFO in the repo can't hang the run.
    # ponytail: whole file is read into memory; stream it if huge files matter.
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise ToolFailed("not_found")
    except PermissionError:
        raise ToolFailed("unreadable")
    except OSError as error:
        raise ToolFailed("symlink_not_followed" if error.errno == errno.ELOOP else "unreadable")
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ToolFailed("not_a_file")
        with os.fdopen(descriptor, "rb", closefd=False) as file:
            return file.read()
    except OSError:
        raise ToolFailed("unreadable")
    finally:
        os.close(descriptor)


def _entry_type(entry: os.DirEntry) -> str:
    if entry.is_symlink():
        return "symlink"
    return "dir" if entry.is_dir(follow_symlinks=False) else "file"


if __name__ == "__main__":
    reader = WorkspaceReader(Path("."))
    print("list_dir .        ->", [entry["name"] for entry in reader.list_dir(".")["entries"]][:10])
    print("read config.py    ->", reader.read_file("config.py", 1, 3)["lines"])
    for escape_path in ("/etc/passwd", "../../etc/passwd"):
        try:
            reader.read_file(escape_path)
        except PathDenied as denied:
            print(f"read {escape_path:<16} -> denied: {denied.reason}")
