# IP_Network_Troubleshooting Architecture Option 1: Deterministic Graph And Rules Agent

## Summary

This architecture treats IP_Network_Troubleshooting as a structured network analysis problem. It minimizes model involvement and solves questions with parsers, graph algorithms, and explicit fault rules. Qwen3.5-35B-A3B is used only for optional ambiguity adjudication and answer repair.

This is the safest architecture for speed, reproducibility, traceability, and exact formatting.

## Best Fit

Use this option if the target is a strong competition submission with predictable runtime, low command count, and high debuggability.

It is especially strong for:

- topology restoration
- path queries
- L2 physical path reconstruction
- known fault classes with clear CLI evidence

It is weaker when the question wording is novel or the fault class is not covered by existing rules.

## High-Level Flow

```text
test.json
  -> DatasetLoader
  -> QuestionClassifier
  -> EntityExtractor
  -> EvidencePlanBuilder
  -> SequentialCliClient
  -> CliParsers
  -> TopologyGraph / ForwardingGraph
  -> Task Solver
  -> FaultRuleEngine
  -> Optional Qwen Adjudicator
  -> AnswerFormatter
  -> TraceWriter
  -> result.csv
```

## Package Layout

```text
IP_Network_Troubleshooting/
  main.py
  trackb/
    config.py
    dataset.py
    runner.py
    trace.py
    cli_client.py
    command_catalog.py
    question_classifier.py
    entity_extractor.py
    answer_formatter.py
    parsers/
      config.py
      interfaces.py
      lldp.py
      arp_nd.py
      mac.py
      stp.py
      routes.py
      ospf.py
      bgp.py
      vxlan.py
      vrrp.py
      bfd.py
      srv6.py
      firewall.py
      linux.py
    graph/
      topology.py
      forwarding.py
      path_search.py
    solvers/
      topology_restore.py
      simple_path.py
      physical_path.py
      fault_localization.py
    rules/
      route_faults.py
      port_faults.py
      protocol_faults.py
      firewall_faults.py
      l2_faults.py
```

## Core Components

### QuestionClassifier

Classifies the task into:

- `topology_restore`
- `simple_path`
- `physical_path`
- `l2_forwarding`
- `fault_localization`

Implementation:

- Regex first.
- Maintain a phrase map from Phase 1 and Phase 2 questions.
- Record confidence and fallback to Qwen classification only if no family wins.

### EntityExtractor

Extracts:

- source device
- target/destination device
- destination IP
- interface names
- candidate device list
- excluded devices
- required output format
- allowed fault reasons

Implementation:

- Device names from `server.py` map plus question tokens.
- IP regex plus mask parsing.
- Interface regexes for `GE`, `GigabitEthernet`, `Eth-Trunk`, `Vlanif`, `Vbdif`, `LoopBack`, `Nve`, `eth0`.
- Exclusion parser for "Do not look for faults on X".

### SequentialCliClient

Responsibilities:

- Serialize tool calls inside a question.
- Enforce global semaphore in remote mode.
- Cache identical `(question_number, device, command)` calls.
- Record latency/status/result in trace.
- Treat 403/404/422 as evidence.

### CommandCatalog

Build commands from semantic actions:

```text
read_config
read_logs
read_alarms
read_lldp
read_interface_brief
read_interface_description
read_arp
read_route_table
read_vpn_route
read_mac_table
read_stp
read_vxlan
read_vrrp
read_bfd
read_srv6
read_firewall_policy
read_nat
read_linux_addr
read_linux_route
```

The catalog is phase-aware:

- Phase 1 local server catalog.
- Phase 2 remote catalog with firewall, NAT, security, and Linux commands.
- Phase 3 catalog configured from docs or live error feedback.

### Parsers

Each parser returns typed facts, not prose.

Examples:

```python
InterfaceFact(device, interface, phy, protocol, ip, mask, description)
LldpEdge(local_device, local_port, remote_device, remote_port)
RouteFact(device, prefix, protocol, next_hop, interface, flags)
ArpFact(device, ip, mac, interface, vlan, vpn_instance)
MacFact(device, mac, vlan, interface, type)
FaultSignal(device, kind, object, evidence)
```

### TopologyGraph

Stores:

- directed and undirected LLDP edges
- description-derived edges
- ARP-derived local interface facts
- physical-port aliases
- interface state
- confidence per edge

Edge precedence:

1. Live LLDP evidence
2. ARP/port evidence when question says ARP prevails
3. Interface description evidence
4. Route/next-hop inference

### ForwardingGraph

Stores:

- L3 route transitions
- L2 MAC forwarding transitions
- VRF/VPN context
- VLAN/STP state
- firewall/NAT/security policy transitions
- host/server ingress and egress links

This graph is used by path and fault solvers.

## Solver Strategies

### Topology Restoration Solver

1. Query target `interface brief`.
2. Query target LLDP if permitted.
3. If target LLDP is denied, query candidate neighbors' LLDP.
4. If LLDP is empty or denied, use interface descriptions.
5. If descriptions conflict with ARP evidence, prefer ARP.
6. Output only UP target interfaces.

Call budget target:

```text
direct target query: 2-5 calls
neighbor reconstruction: 10-25 calls
```

### Simple Path Solver

1. Determine destination IP from question or destination interface.
2. Query source route table.
3. Pick longest-prefix route.
4. Resolve next-hop device from IP interface facts and ARP.
5. Repeat until destination device is reached.
6. Use LLDP/description to fill missing adjacency names.

Call budget target:

```text
10-40 calls
```

### Physical Path Solver

1. Build L2/L3 path skeleton.
2. Expand each hop into physical interfaces using LLDP, MAC, interface description, Eth-Trunk membership, and config.
3. Respect output style from question.
4. Enumerate all equal-cost or redundant paths if requested.

Call budget target:

```text
40-90 calls
```

### Fault Localization Solver

1. Extract allowed reasons and exclusions.
2. Determine likely path devices.
3. Collect only relevant evidence for the named protocols.
4. Run fault rules.
5. Rank candidates by evidence strength.
6. Ask Qwen only if two candidates are tied or a format conversion is uncertain.

Rule examples:

- Route table lacks destination prefix while config contains no route: `missing static route`.
- Route exists in config but not active because next-hop interface is down: usually port `shutdown`.
- Route next-hop points to wrong peer: `static route error`.
- Route flags show blackhole/discard: `blackhole route`.
- Interface is administratively down on required path: `shutdown`.
- Interface address/mask conflicts with peer subnet: `interface IP error`.
- ARP entry points to wrong interface or stale static mapping: `ARP configuration error`.
- OSPF peer missing/down for required adjacency: `OSPF configuration error`.
- BGP peer/EVPN/VPNv4 missing route: `BGP configuration error`.
- VXLAN tunnel/VNI absent or down: `VXLAN configuration error`.
- VRRP dual master or missing state: `global HRP hot redundancy protocol not enabled` or specific VRRP-related fault if requested.
- STP disabled globally or on port: `global STP not enabled` / `port STP not enabled`.
- Security policy lacks source/destination/service permit: `security policy rule not permitting corresponding users`.

## Model Usage

The model is not in the main loop by default.

Allowed model calls:

1. Optional classification repair.
2. Optional fault-candidate adjudication.
3. Final answer repair.

Prompts receive compact facts, not raw CLI dumps.

## Strengths

- Fast and reproducible.
- Lowest command and model-call count.
- Easy to unit test parser/rule behavior.
- Best traceability for exact-match debugging.
- Works well with local extracted outputs.
- Avoids ReAct drift and verbose final answers.

## Weaknesses

- Requires upfront parser and rule investment.
- May miss novel Phase 3 fault types unless rule coverage is broad.
- More engineering effort before first good result.
- Entity extraction must be very robust.

## Implementation Milestones

1. Implement CLI client, trace writer, command catalog.
2. Implement question classifier and entity extraction.
3. Implement LLDP, interface, route, ARP, config parsers.
4. Build topology restoration solver.
5. Build simple path solver.
6. Add physical path solver.
7. Add fault rules in order of observed frequency.
8. Add optional Qwen adjudication.
9. Add batch runner and result writer.

## Recommendation

This should be the backbone of the final implementation. It is the best base to build on, even if we later add model planning or RAG features.

