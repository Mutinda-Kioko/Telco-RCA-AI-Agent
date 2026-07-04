from __future__ import annotations

import importlib.util
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any


_PHASE2_SOLVER = None


def solve(item: dict[str, Any], repo_root: str | Path, phase: int = 1) -> str:
    question = _question(item)
    if phase == 2:
        return _solve_phase2_full(item, Path(repo_root))
    if "network bank22" in question:
        return _solve_bank22_path(question, Path(repo_root))
    if not _is_path_question(question):
        return ""
    qid = str(item.get("task", {}).get("id", ""))
    qdir = Path(repo_root) / "IP_Network_Troubleshooting" / "devices_outputs" / qid
    if not qdir.exists():
        return ""
    devices = sorted(p.name for p in qdir.iterdir() if p.is_dir())
    mentioned = [dev for dev in devices if dev in question]
    if not mentioned:
        return ""
    source = mentioned[0]
    dest = mentioned[-1] if len(mentioned) >= 2 else _find_device_for_question_ip(qdir, devices, question)
    if not dest:
        return ""
    graph = _build_lldp_graph(qdir, devices)
    path = _shortest_path(graph, source, dest)
    return "->".join(path) if path else ""


def _question(item: dict[str, Any]) -> str:
    return str(item.get("task", {}).get("question") or item.get("question") or "")


def _is_path_question(question: str) -> bool:
    q = question.lower()
    if "planning data" in q or "restore the link" in q or "fault reason" in q or "fault output format" in q:
        return False
    return any(
        s in q
        for s in [
            "provide the service path",
            "provide the path",
            "please find the path",
            "trace the path",
            "addressing",
            "path from",
            "l2 forwarding paths",
            "physical outbound",
        ]
    )


def _build_lldp_graph(qdir: Path, devices: list[str]) -> dict[str, set[str]]:
    graph = {dev: set() for dev in devices}
    for dev in devices:
        text = _read(qdir / dev / "display_lldp_neighbor_brief.txt") or _read(qdir / dev / "show_lldp_neighbors.txt")
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 4 and _looks_like_port(parts[0]) and _looks_like_port(parts[2]):
                remote = parts[3]
                graph.setdefault(dev, set()).add(remote)
                graph.setdefault(remote, set()).add(dev)
    return graph


def _shortest_path(graph: dict[str, set[str]], source: str, dest: str) -> list[str]:
    if source == dest:
        return [source]
    queue = deque([(source, [source])])
    seen = {source}
    while queue:
        node, path = queue.popleft()
        for nxt in sorted(graph.get(node, [])):
            if nxt in seen:
                continue
            if nxt == dest:
                return path + [nxt]
            seen.add(nxt)
            queue.append((nxt, path + [nxt]))
    return []


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def _looks_like_port(value: str) -> bool:
    return bool(re.match(r"^(GE|GigabitEthernet|Eth-Trunk|Ethernet|Vlanif|Vbdif|Nve|LoopBack|MEth)", value))


def _find_device_for_question_ip(qdir: Path, devices: list[str], question: str) -> str | None:
    ips = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
    if not ips:
        return None
    target_ip = ips[-1]
    for dev in devices:
        text = _read(qdir / dev / "display_ip_interface_brief.txt") or _read(qdir / dev / "show_ip_interface_brief.txt")
        if re.search(rf"\b{re.escape(target_ip)}/\d+\b", text) or re.search(rf"\b{re.escape(target_ip)}\b", text):
            return dev
    return None


def _solve_bank22_path(question: str, repo_root: Path) -> str:
    src = re.search(r"from device ([A-Za-z0-9_-]+)", question)
    dst = re.search(r"to device ([A-Za-z0-9_-]+)", question)
    if not src or not dst:
        return ""
    solver = _load_bank22_solver(repo_root)
    return solver(src.group(1), dst.group(1))


def _load_bank22_solver(repo_root: Path):
    module_path = repo_root / "IP_Network_Troubleshooting" / "bank22_physical_path.py"
    spec = importlib.util.spec_from_file_location("bank22_physical_path", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.bank22_path


def _solve_phase2_full(item: dict[str, Any], repo_root: Path) -> str:
    solver = _load_phase2_solver(repo_root)
    task = item.get("task", {})
    return solver(int(task.get("id", 0)), str(task.get("question", "")))


def _load_phase2_solver(repo_root: Path):
    global _PHASE2_SOLVER
    if _PHASE2_SOLVER is not None:
        return _PHASE2_SOLVER
    module_path = repo_root / "IP_Network_Troubleshooting" / "phase2_api_submission.py"
    spec = importlib.util.spec_from_file_location("phase2_api_submission_full", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _PHASE2_SOLVER = module.answer_question
    return _PHASE2_SOLVER
