# IP_Network_Troubleshooting Requirements Deep Dive

## Scope

This document captures the implementation requirements for IP_Network_Troubleshooting after reading the challenge docs, phase READMEs, server code, existing IP_Network_Troubleshooting agent scaffolding, extracted `devices_outputs/` content, sample traces, and architecture notes.

The most important conclusion is that IP_Network_Troubleshooting is a constrained network-evidence problem, not a generic chat problem. A strong implementation should be able to gather CLI evidence, parse it into facts, reason over topology and forwarding state, and emit exact answer strings with strict formatting.

## Primary Sources Reviewed

- `info.md`
- `data.md`
- `IP_Network_Troubleshooting/README.md`
- `IP_Network_Troubleshooting/data/Phase_1/README.md`
- `IP_Network_Troubleshooting/data/Phase_2/README.md`
- `IP_Network_Troubleshooting/server.py`
- `IP_Network_Troubleshooting/question_limits_config.json`
- `IP_Network_Troubleshooting/examples/traces.json`
- `IP_Network_Troubleshooting/agent/evaluate_openclaw.py`
- `IP_Network_Troubleshooting/agent/openclaw_config/*.md`
- `IP_Network_Troubleshooting/agent/skills/*.md`
- `architecture/rcagent_concrete_architecture.md`
- `architecture/rca_super_agent_architecture.md`
- `architecture/hermes_agent_architecture_summary.md`
- `architecture/opensre_architecture_summary.md`
- Extracted `IP_Network_Troubleshooting/devices_outputs/`, intentionally ignoring `devices_outputs.zip`

## Challenge Contract

IP_Network_Troubleshooting solves IP network operations and maintenance tasks through a simulated CLI tool server.

Required API body:

```json
{
  "device_name": "DeviceName",
  "command": "display ip routing-table",
  "question_number": "34"
}
```

Local endpoint:

```text
POST http://localhost:7860/api/agent/execute
```

Remote Phase 2 endpoint form:

```text
POST https://<host>/ip/api/agent/execute
```

Every remote request needs:

```text
Authorization: Bearer <token>
Content-Type: application/json
```

The final answer is free text but strict. The model or solver must output exactly the string requested by the question, with no extra explanation, leading/trailing whitespace, or blank lines.

## Model Rule

The competition states that Qwen3.5-35B-A3B is the base model. Fine-tuning is allowed, but replacing it with a different architecture or parameter scale is not allowed.

Architectural implication:

- Use Qwen3.5-35B-A3B as the only model runtime.
- Do not design fallback models, voting systems, or multi-model routers.
- Deterministic code, parsers, graph algorithms, and rule engines are allowed and should do as much work as possible.
- Use the model for planning, ambiguity resolution, and format repair only when deterministic evidence is not enough.

## Phase Requirements

### Phase 1

- 50 IP_Network_Troubleshooting problems.
- Local server source is provided.
- Local extracted output exists under `IP_Network_Troubleshooting/devices_outputs/`.
- API quota in cloud mode: 1,000 calls per participant per day.
- Concurrency limit: at most 2 problems in parallel.
- Tool calls within a single problem must be sequential.
- Score is accuracy only.

### Phase 2

- 100 IP_Network_Troubleshooting problems.
- Remote API requires `question_number`.
- README states one concurrent request per token and 500 API calls per question.
- Public docs contain a mild submission wording conflict: some text says one submission run, while scoring text allows up to three submissions. The implementation should assume a conservative reproducible single run per submission, with full trace capture.
- Accuracy is primary; fewer API calls for correctly solved problems is a tie-breaker.
- Execution trace must be uploaded.

### Phase 3

- 70 unseen problems.
- Organizer executes submitted code and fine-tuned weights in isolated infrastructure.
- Time discount:
  - under 5 minutes: full credit
  - 5 to 10 minutes: 80 percent
  - 10 to 15 minutes: 60 percent
  - over 15 minutes: zero
- Robustness matters because final scoring may use repeated generations.

## Dataset Shape

IP_Network_Troubleshooting data items have this shape:

```json
{
  "scenario_id": "...",
  "task": {
    "question": "...",
    "id": 1
  }
}
```

The `task.id` is the `question_number` used by the CLI API. Public IP_Network_Troubleshooting test files do not contain ground-truth answers. `IP_Network_Troubleshooting/examples/traces.json` contains a small set of labeled examples useful for understanding expected reasoning and output formatting.

Observed counts:

```text
Phase 1: 50 questions
Phase 2: 100 questions
```

Observed question-family distribution from local pattern analysis:

```text
Phase 1:
  topology restoration: about 9
  simple path reconstruction: about 9
  fault/localization-style questions: about 25
  remaining questions overlap path/fault wording

Phase 2:
  fault localization: 66
  path / physical forwarding: 34
  physical-path output format appears in questions 67-100
  L2 forwarding restoration appears in a subset around 71-78
```

## Task Families

### Topology Restoration

Typical wording:

- planning data accidentally deleted
- restore UP interfaces
- supplement link information
- local node name(local port)->remote node name(remote port)

Evidence sources:

- `display lldp neighbor brief`
- `display interface brief`
- `display interface description`
- `display arp`
- neighbor-side LLDP and interface status when the target cannot be queried

Important rule from questions:

- Link-status query is preferred.
- If interface description and ARP-derived port evidence differ, ARP evidence prevails.
- Only UP interfaces should be output.

### Path Query

Typical wording:

- path from source to destination
- source node addresses destination interface/IP
- use `->` to connect node names

Evidence sources:

- destination device `display ip interface brief`
- source and intermediate route tables
- ARP/ND and MAC tables
- LLDP topology
- interface descriptions

Output styles:

- simple node path: `A->B->C`
- physical path: `A(GigabitEthernet...)->B(...)->...`
- outbound-interface path: `A_GE1/0/1->B_GE1/0/2->Destination`

### L2 Forwarding Path

Typical wording:

- restore all L2 forwarding paths
- output physical outbound/inbound ports
- output each path on one line

Evidence sources:

- `display mac-address`
- `display vlan`
- `display stp brief`
- `display stp interface <port>`
- `display interface description`
- `display eth-trunk` or vendor equivalent
- LLDP

### Fault Localization

Typical wording:

- routing faults and port faults
- service unreachable/interrupted/failed
- provide most specific fault reason
- limitations such as "Do not look for faults on Core_SW_02"

Output forms:

```text
fault-node;destination-IP;fault-reason
fault-node;fault-port;fault-reason
```

Fault reasons include:

- blackhole route
- missing static route
- static route error
- ARP configuration error
- Layer 3 loop / routing loop
- BGP configuration error
- OSPF configuration error
- loopback interface IP configuration conflict
- VXLAN configuration error
- L3VPN configuration error
- L2VPN configuration error
- ISIS configuration error
- SRV6-Policy tunnel planning error
- NAT external interface attribute configuration error or configuration missing
- NAT internal interface attribute configuration error or missing
- global STP not enabled
- IP address prefix list missing corresponding user source IP address
- global HRP hot redundancy protocol not enabled
- security policy rule not permitting corresponding users
- shutdown
- interface IP error
- traffic occupying port bandwidth
- MAC address configuration error
- VPN configuration missing
- MTU value configuration error
- host information collection function missing
- interface VLAN configuration error
- port STP not enabled

## Tool Server Behavior

The local `server.py` preloads all `.txt` command outputs into memory.

Cache key shape:

```text
{question_number}/{device_name}/{safe_command_filename}.txt
```

If the question directory does not exist, the local server falls back to `others`.

Responses can be:

- 200 success with CLI output.
- 422 simulated vendor syntax/resource error.
- 403 no permission.
- 404 missing device or missing resource.

Implementation requirement:

All these responses are evidence. For example, a no-permission response may encode "this direct query is intentionally unavailable; use neighbor-side evidence."

## No-Permission Configuration

`question_limits_config.json` contains no-permission rules for 16 Phase 1 questions.

Examples:

- `question_2`: no permission for `display lldp neighbor brief` on `Gamma-Axis-02`.
- `question_4` to `question_6`: LLDP denied on groups of candidate devices.
- `question_11` to `question_15`: route-table access denied on selected path devices.
- `question_19`, `question_20`, `question_22`: ARP denied on selected devices.
- `question_30` to `question_33`: multiple topology commands denied on selected target devices.

Architectural implication:

- The solver must have fallback plans.
- It cannot assume target-device LLDP or route table access.
- Neighbor-side reconstruction is a first-class path, not an error branch.

## Command Surface

The local `server.py` whitelist includes Huawei, Cisco, and H3C command families. The extracted outputs are heavily Huawei-oriented with one Cisco-like `PSS` device.

Most common extracted Phase 1 command output families:

```text
display current-configuration
display interface brief
display interface description
display ip interface brief
display ip routing-table
display arp
display mac-address
display lldp neighbor brief
display logbuffer
display alarm active
display bgp evpn all routing-table
display bgp vpnv4 all routing-table
display ospf peer/routing/lsdb
display vxlan tunnel/troubleshooting
display vrrp verbose
display bfd session all
display srv6-te policy/status
display segment-routing ipv6 local-sid ...
display stp brief/interface ...
show running-config
show ip route
show ip ospf ...
show lldp neighbors
show interface ...
```

Phase 2 README expands the apparent remote API surface beyond local `server.py`, adding:

- Linux/server commands:
  - `ip addr`
  - `ip neigh show dev eth0`
  - `ip route show`
  - `ifconfig`
- Huawei firewall/security commands:
  - `display acl all`
  - `display security-policy`
  - `display zone`
  - `display firewall session table`
  - `display nat policy`
  - `display nat session`
- pipe/include variants:
  - `display current-configuration | include ip route-static`
  - `display current-configuration | include nat`
- broader routing/security terms:
  - NAT, HRP, security policy, prefix list, firewall, ISIS

Architectural implication:

- The command catalog must be phase-aware.
- Local Phase 1 server validation is not the complete final command universe.
- A robust implementation should maintain command "capabilities" separately from concrete server regexes.

## Vendor and Device Notes

Local `DEVICE_VENDOR_MAP` includes:

- Huawei financial network devices such as `Gamma-Aegis-01`, `Beta-Node-01`, `Delta-Axis-02`.
- Huawei PJ network devices such as `Hermes-Prime-01`, `Janus-Prime-02`, `Atlas-Node-01`.
- Cisco `PSS`.

Phase 2 questions mention campus/client/server/firewall naming such as:

- `Core_SW_01`
- `FW_02`
- `GUEST_WIFI_CLIENT01`
- `HQ_FIN_PC01`
- `SZ_Server_Cluster1`
- `BaiduWebServer01`

Architectural implication:

- Do not hard-code only local Phase 1 device names.
- Infer vendor from server response, command availability, naming, and config style.
- Linux hosts must be treated as first-class nodes in Phase 2 path reconstruction.

## Output Validation Requirements

The answer formatter must be strict.

General:

- Strip explanation.
- No leading/trailing whitespace.
- No extra blank lines.
- No extra spaces around `->` or `;`.
- Preserve device names and interface names exactly unless the question explicitly requires expansion such as `GE` to `GigabitEthernet`.

Topology:

```text
LocalNode(LocalPort)->RemoteNode(RemotePort)
```

Simple path:

```text
NodeA->NodeB->NodeC
```

Fault:

```text
FaultNode;destination-IP;fault-reason
FaultNode;fault-port;fault-reason
```

Physical path variants:

```text
node-name(physical-port-name)->node-name(physical-port-name)
node-name_physical-outbound-interface->node-name_physical-outbound-interface->destination-node
```

## Trace Requirements

Phase 2 and Phase 3 require execution traces or make traces operationally important.

Trace events should include:

- question loaded
- classification
- extracted entities
- command plan
- tool call
- tool result status and latency
- raw output hash plus truncated excerpt
- parsed facts
- topology graph updates
- candidate answers
- deterministic rule decisions
- model calls, if any
- final answer
- total command count and elapsed time

## Main Engineering Risks

1. Exact-match scoring makes small formatting mistakes fatal.
2. Public IP_Network_Troubleshooting test files lack labels, so local evaluation is mostly format and trace based.
3. Local server does not fully represent Phase 2 command scope.
4. No-permission rules require fallback evidence strategies.
5. Phase 2 path questions include clients, servers, firewalls, and L2 path nodes.
6. Pure ReAct agents can waste calls and time; pure deterministic systems can miss novel phrasing or protocol edge cases.
7. Command count is a secondary metric in Phase 2.
8. Final Phase 3 time discount requires early stopping and bounded loops.

## Non-Negotiable Implementation Requirements

- Sequential CLI calls inside each question.
- Remote-mode global request semaphore of 1.
- Batch concurrency at most 2 where allowed.
- Per-question command budget.
- Per-question time budget below 15 minutes, preferably below 5 minutes.
- One model runtime only: Qwen3.5-35B-A3B.
- Deterministic answer validation before writing `result.csv`.
- Trace written even for failures/timeouts.
- No dependence on `devices_outputs.zip`; use extracted output during local development.

