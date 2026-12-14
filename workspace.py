"""
WorkspaceReader - the only door to the repository (ARCHITECTURE §8 External systems).

List and read only. There is no write, delete or run method (Rule 3).
Every path goes through resolve() (Rule 2), and symlinks are never followed (§8).

Run: uv run workspace.py
"""

import errno
import os
import stat
from pathlib import Path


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
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    def resolve(self, rel: str) -> Path:
        """Rule 2: deny absolute paths, `..` escapes and symlinks pointing out."""
        if not isinstance(rel, str) or rel == "" or "\x00" in rel:
            raise PathDenied("invalid_path")
        if os.path.isabs(rel) or rel.startswith("~"):
            raise PathDenied("absolute_path")
        try:
            real = (self.root / rel).resolve()
        except (RuntimeError, OSError, ValueError):  # symlink loop, name too long, ...
            raise PathDenied("invalid_path")
        if not real.is_relative_to(self.root):
            raise PathDenied("outside_workspace")
        return real

    def canonical(self, rel: str) -> str:
        """The real path relative to the root: one name per file for reads, citations and checks."""
        return str(self.resolve(rel).relative_to(self.root))

    def list_dir(self, rel: str) -> dict:
        self.resolve(rel)
        path = self.root / rel
        try:
            if path.is_symlink():
                raise ToolFailed("symlink_not_followed")
            if not path.exists():
                raise ToolFailed("not_found")
            if not path.is_dir():
                raise ToolFailed("not_a_directory")
            with os.scandir(path) as it:
                entries = [{"name": e.name, "type": _entry_type(e)} for e in it]
        except OSError:
            raise ToolFailed("unreadable")
        return {"path": rel, "entries": sorted(entries, key=lambda e: e["name"])}

    def read_file(self, rel: str, start_line: int = 1, end_line: int | None = None) -> dict:
        self.resolve(rel)
        data = self._read_bytes(self.root / rel)
        if b"\x00" in data[:8192]:
            raise ToolFailed("binary_file")
        lines = data.decode("utf-8", errors="replace").splitlines()
        total = len(lines)
        start = max(1, start_line)
        end = total if end_line is None else min(end_line, total)
        if start > end:
            raise ToolFailed("bad_range")
        return {"path": rel, "start_line": start, "end_line": end,
                "total_lines": total, "lines": lines[start - 1:end]}

    @staticmethod
    def _read_bytes(path: Path) -> bytes:
        # O_NOFOLLOW: a symlink as the last path part is refused, never followed.
        # O_NONBLOCK: a FIFO in the repo can't hang the run.
        # ponytail: whole file is read into memory; stream it if huge files matter.
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            raise ToolFailed("not_found")
        except PermissionError:
            raise ToolFailed("unreadable")
        except OSError as e:
            raise ToolFailed("symlink_not_followed" if e.errno == errno.ELOOP else "unreadable")
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ToolFailed("not_a_file")
            with os.fdopen(fd, "rb", closefd=False) as f:
                return f.read()
        except OSError:
            raise ToolFailed("unreadable")
        finally:
            os.close(fd)


def _entry_type(entry: os.DirEntry) -> str:
    if entry.is_symlink():
        return "symlink"
    return "dir" if entry.is_dir(follow_symlinks=False) else "file"


if __name__ == "__main__":
    reader = WorkspaceReader(Path("."))
    print("list_dir .        ->", [e["name"] for e in reader.list_dir(".")["entries"]][:10])
    print("read config.py    ->", reader.read_file("config.py", 1, 3)["lines"])
    for bad in ("/etc/passwd", "../../etc/passwd"):
        try:
            reader.read_file(bad)
        except PathDenied as e:
            print(f"read {bad:<16} -> denied: {e.reason}")
