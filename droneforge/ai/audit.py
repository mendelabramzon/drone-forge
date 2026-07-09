"""AI operation audit log: JSONL-backed ledger of every LLM call."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class AIOperation:
    operation_id: str          # UUID
    timestamp_utc: str         # ISO 8601
    prompt_id: str             # links to PromptVersion.id
    prompt_version: int
    prompt_hash: str           # for drift detection
    model_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ms: int | None = None
    status: str = "success"    # "success", "error", "timeout"
    error: str | None = None
    component_id: str | None = None
    result_summary: str | None = None


class AIAuditLog:
    """Append-only JSONL audit log for AI operations."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def record(self, op: AIOperation) -> None:
        """Append one operation record to the JSONL log."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a") as f:
            f.write(json.dumps(asdict(op), sort_keys=True) + "\n")

    def _read_all(self) -> list[AIOperation]:
        if not self.path.exists():
            return []
        ops = []
        for line in self.path.read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                ops.append(AIOperation(**d))
        return ops

    def operations(
        self,
        prompt_name: str | None = None,
        since: str | None = None,
    ) -> list[AIOperation]:
        """Return operations, optionally filtered by prompt name or timestamp."""
        ops = self._read_all()
        if prompt_name is not None:
            ops = [
                o for o in ops
                if o.prompt_id.startswith(prompt_name + "-v")
                or o.prompt_id == prompt_name
            ]
        if since is not None:
            ops = [o for o in ops if o.timestamp_utc >= since]
        return ops

    def summary(self) -> dict:
        """Aggregate stats: total ops, by prompt, by status, avg duration."""
        ops = self._read_all()
        by_prompt: dict[str, int] = {}
        by_status: dict[str, int] = {}
        durations: list[int] = []
        for o in ops:
            # Extract prompt name from prompt_id (strip -vN suffix)
            name = o.prompt_id.rsplit("-v", 1)[0] if "-v" in o.prompt_id else o.prompt_id
            by_prompt[name] = by_prompt.get(name, 0) + 1
            by_status[o.status] = by_status.get(o.status, 0) + 1
            if o.duration_ms is not None:
                durations.append(o.duration_ms)
        return {
            "total": len(ops),
            "by_prompt": by_prompt,
            "by_status": by_status,
            "avg_duration_ms": (
                round(sum(durations) / len(durations)) if durations else None
            ),
        }
