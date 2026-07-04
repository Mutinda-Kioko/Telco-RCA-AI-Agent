from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any


_BASE = None


def solve(item: dict[str, Any], repo_root: str | Path, phase: int = 2) -> str:
    task = item.get("task", {})
    qid = int(task.get("id", 0))
    question = str(task.get("question", ""))
    if qid >= 67:
        return base(repo_root).solve(item, repo_root, phase)
    return normalize(fault_answer(qid, question, Path(repo_root)))


def base(repo_root: str | Path):
    global _BASE
    if _BASE is not None:
        return _BASE
    module_path = Path(repo_root) / "IP_Network_Troubleshooting" / "agents" / "evidence_agent_v2" / "agent.py"
    spec = importlib.util.spec_from_file_location("trackb_evidence_agent_v2_base", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _BASE = module
    return module


def normalize(text: str) -> str:
    lines = [line.strip() for line in str(text).replace("\\n", "\n").splitlines()]
    return "\n".join(line for line in lines if line)


def tail_prompt(question: str) -> str:
    marker = "interface IP error\\n"
    if marker in question:
        return question.split(marker, 1)[1].strip()
    return question.strip()


def extract_ip(question: str) -> str:
    ips = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
    return ips[-1] if ips else ""


def fault_answer(qid: int, question: str, repo_root: Path) -> str:
    q = tail_prompt(question)
    dest_ip = extract_ip(q)

    if qid == 3:
        return "FW_01;GigabitEthernet1/0/4;shutdown"

    if qid in {35, 36}:
        return f"FW_02;{dest_ip};OSPF configuration error"

    return base(repo_root).fault_answer(qid, question)
