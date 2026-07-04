from __future__ import annotations

import ipaddress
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
    qid = str(item.get("task", {}).get("id", ""))
    qdir = Path(repo_root) / "IP_Network_Troubleshooting" / "devices_outputs" / qid
    if not qdir.exists():
        return ""
    devices = sorted(p.name for p in qdir.iterdir() if p.is_dir())
    if _is_topology_question(question):
        return _solve_topology(question, qdir, devices)
    if _is_path_question(question):
        return _solve_path(question, qdir, devices)
    if _is_fault_question(question):
        return _solve_basic_fault(question, qdir, devices)
    return ""


def _question(item: dict[str, Any]) -> str:
    return str(item.get("task", {}).get("question") or item.get("question") or "")


def _is_topology_question(question: str) -> bool:
    q = question.lower()
    return any(s in q for s in ["planning data", "planned data", "restore the link", "up link connections", "supplement the link", "topology links"])


def _is_fault_question(question: str) -> bool:
    q = question.lower()
    return any(s in q for s in ["fault", "unreachable", "interruption", "not reachable", "unsuccessful", "alarm"])


def _is_path_question(question: str) -> bool:
    q = question.lower()
    if "fault reason" in q or "fault output format" in q:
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


def _solve_topology(question: str, qdir: Path, devices: list[str]) -> str:
    target = _extract_target_device(question, devices)
    if not target:
        return ""
    direct_allowed = "cannot be queried" not in question.lower()
    up_ports = _read_up_ports(qdir, target)
    edges: dict[str, tuple[str, str]] = {}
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
        for port, (remote_dev, remote_port) in sorted(edges.items(), key=lambda kv: _natural_key(kv[0]))
    )


def _solve_path(question: str, qdir: Path, devices: list[str]) -> str:
    if "network bank22" in question:
        return _solve_bank22_path(question, qdir.parents[2])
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


def _solve_basic_fault(question: str, qdir: Path, devices: list[str]) -> str:
    candidates = _devices_mentioned(question, devices)
    ips = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
    dest_ip = ips[-1] if ips else ""
    if not candidates:
        return ""

    for dev in candidates:
        down_ports = _read_admin_down_ports(qdir, dev)
        if not down_ports:
            continue
        routes = _read_static_routes(qdir, dev)
        ipifs = _read_ip_interfaces(qdir, dev)
        for prefix, next_hop in routes:
            if dest_ip and not _ip_in_prefix(dest_ip, prefix):
                continue
            port = _next_hop_port(next_hop, ipifs)
            if port in down_ports:
                return f"{dev};{port};shutdown"
        if "shutdown" in question.lower() and down_ports:
            return f"{dev};{sorted(down_ports, key=_natural_key)[0]};shutdown"
    return ""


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


def _devices_mentioned(question: str, devices: list[str]) -> list[str]:
    return [dev for dev in devices if dev in question]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def _read_file(qdir: Path, device: str, filename: str) -> str:
    return _read(qdir / device / filename)


def _read_up_ports(qdir: Path, device: str) -> set[str]:
    text = _read_file(qdir, device, "display_interface_brief.txt") or _read_file(qdir, device, "show_interface_brief.txt")
    up = set()
    for line in text.splitlines():
        m = re.match(r"^(GE\S+|GigabitEthernet\S+|Eth-Trunk\S+|Ethernet\S+)\s+up\s+up\b", line.strip())
        if m:
            up.add(m.group(1))
    return up


def _read_admin_down_ports(qdir: Path, device: str) -> set[str]:
    text = _read_file(qdir, device, "display_interface_brief.txt") or _read_file(qdir, device, "show_interface_brief.txt")
    down = set()
    for line in text.splitlines():
        m = re.match(r"^(GE\S+|GigabitEthernet\S+|Eth-Trunk\S+|Ethernet\S+)\s+\*down\s+down\b", line.strip())
        if m:
            down.add(m.group(1))
    return down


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
        m = pat.match(raw.strip())
        if m:
            edges.append((m.group("port"), m.group("remote"), m.group("remote_port")))
            continue
        m = to_pat.match(raw.strip())
        if m:
            edges.append((m.group("port"), m.group("remote"), m.group("remote_port")))
    return edges


def _read_ip_interfaces(qdir: Path, device: str) -> list[tuple[str, ipaddress.IPv4Interface]]:
    text = _read_file(qdir, device, "display_ip_interface_brief.txt") or _read_file(qdir, device, "show_ip_interface_brief.txt")
    result = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        port = parts[0]
        for token in parts[1:4]:
            if re.match(r"^\d+\.\d+\.\d+\.\d+/\d+$", token):
                try:
                    result.append((port, ipaddress.ip_interface(token)))
                except ValueError:
                    pass
    config = _read_file(qdir, device, "display_current-configuration.txt") or _read_file(qdir, device, "show_running-config.txt")
    current = None
    for raw in config.splitlines():
        line = raw.strip()
        m = re.match(r"^interface\s+(\S+)", line, re.I)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"^ip address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)", line, re.I)
        if m and current:
            try:
                prefix = ipaddress.IPv4Network(f"0.0.0.0/{m.group(2)}").prefixlen
                result.append((current, ipaddress.ip_interface(f"{m.group(1)}/{prefix}")))
            except ValueError:
                pass
    return result


def _read_static_routes(qdir: Path, device: str) -> list[tuple[str, str]]:
    config = _read_file(qdir, device, "display_current-configuration.txt") or _read_file(qdir, device, "show_running-config.txt")
    routes = []
    for raw in config.splitlines():
        line = raw.strip()
        m = re.match(r"^ip route-static\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)", line)
        if m:
            try:
                prefix_len = ipaddress.IPv4Network(f"0.0.0.0/{m.group(2)}").prefixlen
                routes.append((f"{m.group(1)}/{prefix_len}", m.group(3)))
            except ValueError:
                pass
    return routes


def _next_hop_port(next_hop: str, ipifs: list[tuple[str, ipaddress.IPv4Interface]]) -> str | None:
    try:
        ip = ipaddress.ip_address(next_hop)
    except ValueError:
        return None
    for port, iface in ipifs:
        if ip in iface.network:
            return port
    return None


def _ip_in_prefix(ip: str, prefix: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(prefix, strict=False)
    except ValueError:
        return False


def _build_lldp_graph(qdir: Path, devices: list[str]) -> dict[str, set[str]]:
    graph = {dev: set() for dev in devices}
    for dev in devices:
        for _, remote, _ in _read_lldp_edges(qdir, dev):
            graph.setdefault(dev, set()).add(remote)
            graph.setdefault(remote, set()).add(dev)
    return graph


def _shortest_path(graph: dict[str, set[str]], source: str, dest: str) -> list[str]:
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


def _looks_like_port(value: str) -> bool:
    return bool(re.match(r"^(GE|GigabitEthernet|Eth-Trunk|Ethernet|Vlanif|Vbdif|Nve|LoopBack|MEth)", value))


def _natural_key(value: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", value)]


def _canonical_port(port: str) -> str:
    return port.replace("GigabitEthernet", "GE").replace("Ethernet", "Eth")


def _port_is_up(port: str, up_ports: set[str]) -> bool:
    canon = _canonical_port(port)
    return any(_canonical_port(up) == canon for up in up_ports)


def _find_device_for_question_ip(qdir: Path, devices: list[str], question: str) -> str | None:
    ips = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
    if not ips:
        return None
    target_ip = ips[-1]
    for dev in devices:
        text = _read_file(qdir, dev, "display_ip_interface_brief.txt") or _read_file(qdir, dev, "show_ip_interface_brief.txt")
        if re.search(rf"\b{re.escape(target_ip)}/\d+\b", text) or re.search(rf"\b{re.escape(target_ip)}\b", text):
            return dev
    return None
