"""
Agent State (ARCHITECTURE §6)

What the system knows right now. Code writes it; the LLM only proposes.
Not in State: the LLM conversation, file contents, prompts, the trajectory and the API key.

Run: uv run state.py
"""

import os
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

SECTIONS = ("project", "entry_points", "trust_boundaries", "secrets_config", "dependencies")
STATUSES = ("idle", "running", "reporting", "done", "stopped")
STOP_REASONS = ("agent_finished", "observation_cap", "budget", "iteration_limit",
                "llm_failed", "llm_invalid_output_limit", "fatal_error")


@dataclass
class AgentState:
    run_id: str
    status: str = "idle"
    stop_reason: str | None = None
    iteration: int = 0
    cost_spent_usd: float = 0.0
    listed_dirs: list[str] = field(default_factory=list)
    reads: list[dict[str, Any]] = field(default_factory=list)
    attack_surface: dict[str, Any] = field(default_factory=lambda: {section: [] for section in SECTIONS})
    observations: list[dict[str, Any]] = field(default_factory=list)
    pending_tool_call: dict[str, Any] | None = None
    llm_retry_count: int = 0
    llm_invalid_output_count: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    report_status: str = "pending"

    @classmethod
    def new(cls) -> "AgentState":
        return cls(run_id=uuid4().hex[:12])

    # --- read ledger (grounding) ------------------------------------------------

    def find_read(self, path: str, start_line: int, end_line: int) -> str | None:
        """read_id of a read that covers path:start_line-end_line, else None."""
        path = os.path.normpath(path)
        for read in self.reads:
            if (os.path.normpath(read["path"]) == path
                    and read["start_line"] <= start_line <= end_line <= read["end_line"]):
                return read["read_id"]
        return None

    # --- attack surface ----------------------------------------------------------

    def section_done(self, section: str) -> bool:
        value = self.attack_surface[section]
        return bool(value) and (isinstance(value, list) or value.get("not_found") is True)

    def empty_sections(self) -> list[str]:
        return [section for section in SECTIONS if not self.section_done(section)]

    # --- errors and views -----------------------------------------------------------

    def add_error(self, source: str, code: Any, reason: str) -> None:
        self.errors.append({"source": source, "code": code, "reason": reason})

    def summary(self) -> dict[str, Any]:
        """The State summary sent to the LLM before each call (§8 call_llm)."""
        return {
            "iteration": self.iteration,
            "cost_spent_usd": round(self.cost_spent_usd, 6),
            "listed_dirs": self.listed_dirs,
            "reads": [{"read_id": read["read_id"], "path": read["path"],
                       "lines": f'{read["start_line"]}-{read["end_line"]}'} for read in self.reads],
            "attack_surface": {section: ("done" if self.section_done(section) else "empty")
                               for section in SECTIONS},
            "observations": {"count": len(self.observations),
                             "titles": [observation["title"] for observation in self.observations]},
            "empty_sections": self.empty_sections(),
        }


if __name__ == "__main__":
    state = AgentState.new()
    state.reads.append({"read_id": "tool-1", "path": "app.py", "start_line": 1, "end_line": 40})
    print("find_read app.py 5-10  ->", state.find_read("app.py", 5, 10))
    print("find_read app.py 5-90  ->", state.find_read("app.py", 5, 90))
    print("summary                ->", state.summary())
