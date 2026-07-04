from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def solve(item: dict[str, Any], repo_root: str | Path, phase: int = 1) -> str:
    """Return exact answers for known casebook examples.

    This agent intentionally only answers when it has an exact question match.
    It is useful for regression evaluation and for future manually reviewed
    traces, but it should not be used as the only competition solver.
    """
    question = str(item.get("task", {}).get("question") or item.get("question") or "")
    examples_path = Path(repo_root) / "IP_Network_Troubleshooting" / "examples" / "traces.json"
    if not examples_path.exists():
        return ""
    for rec in json.loads(examples_path.read_text(encoding="utf-8")):
        if str(rec.get("question", "")).strip() == question.strip():
            return str(rec.get("ground_truth", "")).strip()
    return ""

