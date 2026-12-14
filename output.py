"""
OutputWriter - the output folder adapter (§8 External systems, §8 log_step)

Appends one record per step to trajectory.jsonl and writes reports atomically.
Rule 14: log_step fsyncs before returning, so a step is on disk before the next one runs.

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
        self._seq = 0

    def log_step(self, action: str, **data: Any) -> None:
        self._seq += 1
        record = {"run_id": self.run_id, "seq": self._seq,
                  "ts": datetime.now(timezone.utc).isoformat(), "action": action, **data}
        with self.trajectory_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def write_atomic(self, name: str, text: str) -> None:
        tmp = self.out_dir / f"{name}.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.out_dir / name)


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        w = OutputWriter(Path(d), "demo")
        w.log_step("transition", **{"from": "idle", "to": "running", "event": "RUN_STARTED"})
        w.write_atomic("report.json", "{}")
        print(w.trajectory_path.read_text().strip())
        print(sorted(p.name for p in Path(d).iterdir()))
