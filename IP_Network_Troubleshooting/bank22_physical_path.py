from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Link:
    left_node: str
    left_port: str
    right_node: str
    right_port: str


BASE_LINKS = [
    Link("DEV-BL-01", "GigabitEthernet1/0/0", "DEV-SP-01", "GigabitEthernet1/0/0"),
    Link("DEV-BL-01", "GigabitEthernet1/0/1", "DEV-SP-02", "GigabitEthernet1/0/0"),
    Link("DEV-BL-01", "GigabitEthernet1/0/2", "DEV-PE-01", "GigabitEthernet1/0/0"),
]

VM_OVERLAY_LINKS = [
    Link("DEV-VM-02", "eth0", "DEV-SL-01", "Eth-Trunk1.103"),
    Link("DEV-SL-01", "GigabitEthernet1/0/0", "DEV-SP-01", "GigabitEthernet1/0/2"),
    Link("DEV-SL-01", "GigabitEthernet1/0/1", "DEV-SP-02", "GigabitEthernet1/0/2"),
    *BASE_LINKS,
]

PE3_RESTORE_LINKS = [
    Link("DEV-BL-01", "GigabitEthernet1/0/0", "DEV-SP-01", "GigabitEthernet1/0/0"),
    Link("DEV-BL-01", "GigabitEthernet1/0/1", "DEV-SP-02", "GigabitEthernet1/0/0"),
    Link("DEV-SP-01", "GigabitEthernet1/0/2", "DEV-PE-03", "GigabitEthernet1/0/0"),
    Link("DEV-SP-02", "GigabitEthernet1/0/2", "DEV-PE-03", "GigabitEthernet1/0/1"),
]


EdgeStep = tuple[str, str, str, str]


def bank22_path(src: str, dst: str) -> str:
    """Generate bank22 physical path answers from the selected link model."""
    paths = _all_shortest_paths(_links_for(src, dst), src, dst)
    return "\n".join(_format_path(path) for path in paths)


def _links_for(src: str, dst: str) -> list[Link]:
    endpoints = {src, dst}
    if "DEV-VM-02" in endpoints:
        return VM_OVERLAY_LINKS
    if "DEV-PE-03" in endpoints:
        return PE3_RESTORE_LINKS
    return BASE_LINKS


def _all_shortest_paths(links: list[Link], src: str, dst: str) -> list[list[EdgeStep]]:
    graph: dict[str, list[EdgeStep]] = defaultdict(list)
    for link in links:
        graph[link.left_node].append((link.left_node, link.left_port, link.right_node, link.right_port))
        graph[link.right_node].append((link.right_node, link.right_port, link.left_node, link.left_port))

    results: list[list[EdgeStep]] = []
    best_len: int | None = None
    queue = deque([(src, [])])
    while queue:
        node, path = queue.popleft()
        if best_len is not None and len(path) >= best_len:
            continue
        visited = {src} | {step[2] for step in path}
        for step in sorted(graph.get(node, []), key=lambda edge: (edge[2], edge[1], edge[3])):
            next_node = step[2]
            if next_node in visited:
                continue
            next_path = [*path, step]
            if next_node == dst:
                best_len = len(next_path) if best_len is None else best_len
                if len(next_path) == best_len:
                    results.append(next_path)
                continue
            queue.append((next_node, next_path))
    return sorted(results, key=_path_sort_key)


def _format_path(path: list[EdgeStep]) -> str:
    if not path:
        return ""
    parts = [f"{path[0][0]}({path[0][1]})"]
    for index, step in enumerate(path[1:], 1):
        previous = path[index - 1]
        current_node = step[0]
        parts.append(f"{current_node}({previous[3]})")
        parts.append(f"{current_node}({step[1]})")
    last = path[-1]
    parts.append(f"{last[2]}({last[3]})")
    return "->".join(parts)


def _path_sort_key(path: list[EdgeStep]) -> tuple[str, ...]:
    tokens: list[str] = []
    for left_node, left_port, right_node, right_port in path:
        tokens.extend([left_node, left_port, right_node, right_port])
    return tuple(tokens)
