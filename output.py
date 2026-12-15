"""
OutputWriter - the only code that writes to the output folder

Appends one record per step to trajectory.jsonl and writes reports atomically.
log_step fsyncs before returning, so a step is on disk before the next one runs and a crash loses nothing.
trajectory.json is an indented copy for people, written once when the run ends.

Run: uv run output.py
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class OutputWriter:
    def __init__(self, out_dir: Path, run_id: str):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.trajectory_path = self.out_dir / "trajectory.jsonl"
        self.trajectory_path.write_text("")
        (self.out_dir / "trajectory.json").unlink(missing_ok=True)  # an earlier run's copy
        self._sequence = 0

    def log_step(self, action: str, **data: Any) -> None:
        self._sequence += 1
        record = {"run_id": self.run_id, "seq": self._sequence,
                  "ts": datetime.now(timezone.utc).isoformat(), "action": action, **data}
        with self.trajectory_path.open("a", encoding="utf-8") as trajectory_file:
            trajectory_file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            trajectory_file.flush()
            os.fsync(trajectory_file.fileno())

    def write_readable_trajectory(self) -> None:
        """Copy trajectory.jsonl to an indented JSON list that an editor can fold and expand."""
        lines = self.trajectory_path.read_text(encoding="utf-8").split("\n")
        steps = [json.loads(line) for line in lines if line]
        self.write_atomic("trajectory.json", json.dumps(steps, indent=2, ensure_ascii=False))

    def write_atomic(self, name: str, text: str) -> None:
        temporary_path = self.out_dir / f"{name}.tmp"
        temporary_path.write_text(text, encoding="utf-8")
        os.replace(temporary_path, self.out_dir / name)


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as demo_dir:
        writer = OutputWriter(Path(demo_dir), "demo")
        writer.log_step("transition", **{"from": "idle", "to": "running", "event": "RUN_STARTED"})
        writer.write_atomic("report.json", "{}")
        print(writer.trajectory_path.read_text().strip())
        print(sorted(path.name for path in Path(demo_dir).iterdir()))
