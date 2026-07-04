from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def solve(item: dict[str, Any], repo_root: str | Path, phase: int = 1) -> str:
    question = _question(item)
    if not _is_topology_question(question):
        return ""
    qid = str(item.get("task", {}).get("id", ""))
    root = Path(repo_root)
    qdir = root / "IP_Network_Troubleshooting" / "devices_outputs" / qid
    if not qdir.exists():
        return ""
    devices = sorted(p.name for p in qdir.iterdir() if p.is_dir())
    target = _extract_target_device(question, devices)
    if not target:
        return ""

    direct_allowed = "cannot be queried" not in question.lower() and "cannot be queried from" not in question.lower()
    edges: dict[str, tuple[str, str]] = {}
    up_ports = _read_up_ports(qdir, target)

    if direct_allowed:
        for local_port, remote_dev, remote_port in _read_lldp_edges(qdir, target):
            if not up_ports or _port_is_up(local_port, up_ports):
                edges[local_port] = (remote_dev, remote_port)

    if not edges:
        candidates = _devices_mentioned(question, devices)
        if len(candidates) <= 1:
            candidates = devices
        for dev in candidates:
            if dev == target:
                continue
            for local_port, remote_dev, remote_port in _read_lldp_edges(qdir, dev):
                if remote_dev == target:
                    edges[remote_port] = (dev, local_port)

    if not edges:
        for local_port, remote_dev, remote_port in _read_description_edges(qdir, target):
            if not up_ports or _port_is_up(local_port, up_ports):
                edges[local_port] = (remote_dev, remote_port)

    return "\n".join(
        f"{target}({port})->{remote_dev}({remote_port})"
        for port, (remote_dev, remote_port) in sorted(edges.items(), key=lambda kv: _natural_port_key(kv[0]))
    )


def _question(item: dict[str, Any]) -> str:
    return str(item.get("task", {}).get("question") or item.get("question") or "")


def _is_topology_question(question: str) -> bool:
    q = question.lower()
    return any(s in q for s in ["planning data", "planned data", "restore the link", "up link connections", "supplement the link", "topology links"])


def _devices_mentioned(question: str, devices: list[str]) -> list[str]:
    return [dev for dev in devices if dev in question]


def _extract_target_device(question: str, devices: list[str]) -> str | None:
    mentioned = _devices_mentioned(question, devices)
    if not mentioned:
        return None
    q = question.lower()
    for dev in mentioned:
        dl = dev.lower()
        if f"of {dl}" in q or f"for {dl}" in q or f"on the {dl}" in q or f"{dl} node" in q:
            return dev
    return mentioned[0]


def _read_file(qdir: Path, device: str, filename: str) -> str:
    path = qdir / device / filename
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _read_up_ports(qdir: Path, device: str) -> set[str]:
    text = _read_file(qdir, device, "display_interface_brief.txt")
    up: set[str] = set()
    for line in text.splitlines():
        m = re.match(r"^(GE\S+|GigabitEthernet\S+|Eth-Trunk\S+|Ethernet\S+)\s+up\s+up\b", line.strip())
        if m:
            up.add(m.group(1))
    return up


def _read_lldp_edges(qdir: Path, device: str) -> list[tuple[str, str, str]]:
    text = _read_file(qdir, device, "display_lldp_neighbor_brief.txt") or _read_file(qdir, device, "show_lldp_neighbors.txt")
    edges = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and _looks_like_port(parts[0]) and _looks_like_port(parts[2]):
            edges.append((parts[0], parts[3], parts[2]))
    return edges


def _read_description_edges(qdir: Path, device: str) -> list[tuple[str, str, str]]:
    text = _read_file(qdir, device, "display_interface_description.txt") or _read_file(qdir, device, "show_interface_description.txt")
    edges = []
    pat = re.compile(r"^(?P<port>\S+)\s+\S+\s+\S+\s+From_(?P<local>.+?)_(?P<local_port>[A-Za-z]+[\w/().:-]+)_To_(?P<remote>.+?)_(?P<remote_port>[A-Za-z]+[\w/().:-]+)")
    to_pat = re.compile(r"^(?P<port>\S+)\s+\S+\s+\S+\s+(?:To|to)[-_ ](?P<remote>.+)[-_ ](?P<remote_port>(?:GE|GigabitEthernet|Eth|Ethernet)[\w/().:-]+)\s*$")
    for raw in text.splitlines():
        line = raw.strip()
        m = pat.match(line)
        if m:
            edges.append((m.group("port"), m.group("remote"), m.group("remote_port")))
            continue
        m = to_pat.match(line)
        if m:
            edges.append((m.group("port"), m.group("remote"), m.group("remote_port")))
    return edges


def _looks_like_port(value: str) -> bool:
    return bool(re.match(r"^(GE|GigabitEthernet|Eth-Trunk|Ethernet|Vlanif|Vbdif|Nve|LoopBack|MEth)", value))


def _natural_port_key(port: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", port)]


def _canonical_port(port: str) -> str:
    return port.replace("GigabitEthernet", "GE").replace("Ethernet", "Eth")


def _port_is_up(port: str, up_ports: set[str]) -> bool:
    canon = _canonical_port(port)
    return any(_canonical_port(up) == canon for up in up_ports)
