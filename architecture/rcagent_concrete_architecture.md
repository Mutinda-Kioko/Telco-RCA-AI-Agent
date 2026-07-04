# Concrete rcAgent Architecture

## What The Data Says

This architecture is grounded in `info.md`, `data.md`, both track READMEs, phase README files, representative JSON samples, server code, and the existing architecture summaries.

Observed dataset shape:

- Wireless_Troubleshooting Phase 1: 2000 train, 500 test.
- Wireless_Troubleshooting Phase 2: 500 test.
- Wireless_Troubleshooting Phase 1 train tags: 1701 single-answer, 299 multiple-answer.
- Wireless_Troubleshooting Phase 1 test tags: 433 single-answer, 67 multiple-answer.
- Wireless_Troubleshooting Phase 2 test tags: 298 single-answer, 202 multiple-answer.
- Wireless_Troubleshooting Phase 1 options: always 22 options.
- Wireless_Troubleshooting Phase 2 options: always 24 options.
- Wireless_Troubleshooting data fields: `user_plane_data`, `network_configuration_data`, `signaling_plane_data`, `traffic_data`, `mr_data`, `notes`, `collection_method`.
- Wireless_Troubleshooting context fields: `description`, `wireless_network_information`.
- IP_Network_Troubleshooting Phase 1: 50 questions.
- IP_Network_Troubleshooting Phase 2: 100 questions.
- IP_Network_Troubleshooting data item shape: `scenario_id`, `task.question`, `task.id`.
- IP_Network_Troubleshooting Phase 1 contains topology restoration, path query, and fault localization tasks.
- IP_Network_Troubleshooting Phase 2 contains 66 fault-localization tasks followed by 34 path / L2 forwarding restoration tasks.

Important apparent contradiction: some public `test.json` files include `answer`; the agent must treat those as local evaluation labels only and never rely on answer fields in final/private runs.

## rcAgent Design Goal

`rcAgent` is a lean, single-model, evidence-first RCA agent.

It uses:

- One model runtime: `Qwen3.5-35B-A3B` through one OpenAI-compatible client.
- Deterministic parsers and scorers wherever the dataset is structured.
- Model calls for planning, hypothesis adjudication, and exact final wording only when useful.
- Track-specific controllers instead of one generic do-everything loop.

It does not use:

- Fallback models.
- Model voting.
- Mixture-of-agents.
- Subagents.
- Browser tools.
- Messaging gateways.
- Autonomous skill writing.

## Runtime Layout

```text
main.py
  -> RunConfig
  -> DatasetLoader
  -> SubmissionPlanner
  -> rcAgent
       -> ModelClient(Qwen3.5-35B-A3B)
       -> TrackRouter
       -> TraceWriter
       -> TrackAController
       -> TrackBController
  -> ResultWriter
```

Recommended package layout:

```text
rcagent/
  __init__.py
  config.py
  main.py
  agent.py
  model_client.py
  task.py
  tracing.py
  results.py
  prompts.py
  tracks/
    track_a_controller.py
    track_b_controller.py
  tools/
    registry.py
    track_a_api.py
    track_b_cli.py
    answer_tools.py
  wireless/
    data_provider.py
    parsers.py
    features.py
    option_scorer.py
  ip/
    question_classifier.py
    command_catalog.py
    command_planner.py
    cli_parsers.py
    topology_graph.py
    fault_rules.py
    answer_formatter.py
  skills/
    wireless_optimization.md
    infra_maintenance.md
    l2_link.md
    l3_route.md
    adv_tunnel.md
```

## Core Data Contracts

### TaskEnvelope

Normalized task object.

```python
class TaskEnvelope:
    scenario_id: str
    track: Literal["A", "B"]
    question_id: str
    question_text: str
    options: list[AnswerOption]
    tag: str | None
    expected_output: Literal[
        "track_a_single",
        "track_a_multi",
        "track_b_topology_links",
        "track_b_path",
        "track_b_l2_forwarding_paths",
        "track_b_fault_lines",
        "track_b_free_text",
    ]
    raw: dict
```

### InvestigationState

Per-question mutable state.

```python
class InvestigationState:
    task: TaskEnvelope
    phase: str
    loop_count: int
    model_calls: int
    tool_calls: int
    evidence: EvidenceStore
    plan: list[PlannedAction]
    diagnosis: dict
    answer_candidates: list[AnswerCandidate]
    final_answer: str | None
    errors: list[dict]
```

### EvidenceRecord

Append-only evidence unit.

```python
class EvidenceRecord:
    id: str
    source: str
    tool_name: str
    args: dict
    raw: str | dict
    parsed: dict
    confidence: float
    timestamp: str
```

### TraceEvent

JSONL event unit.

```python
class TraceEvent:
    scenario_id: str
    track: str
    question_id: str
    event_type: str
    elapsed_ms: int
    payload: dict
```

## Shared Agent Loop

The OpenSRE-style graph becomes a normal Python controller:

```text
normalize_task
  -> classify_task
  -> load_static_skills
  -> seed_evidence
  -> plan_actions
  -> execute_actions
  -> merge_and_parse_evidence
  -> diagnose_or_continue
  -> validate_and_publish
```

The Hermes-style loop is used only inside model-assisted steps:

```text
build compact prompt
call Qwen
parse strict JSON or final text
repair if needed
record trace
```

The model never sees full raw telemetry or full command dumps unless the parser cannot summarize them safely.

## Wireless_Troubleshooting Controller

Wireless_Troubleshooting should be mostly deterministic. The task template is stable, options are structured, and every scenario contains wireless CSV-like data.

### Wireless_Troubleshooting Inputs

Use the local JSON data when present for speed. Keep the API adapter as the canonical fallback because the challenge frames Wireless_Troubleshooting around server tools.

Data sources:

- `user_plane_data`: timestamped UE location, serving PCI, RSRP, SINR, throughput, CCE, MCS, RB, BLER, neighbor top sets.
- `network_configuration_data`: cell location, azimuth, tilt, height, PCI, band, ARFCN, bandwidth, power, thresholds, neighbor relation, PDCCH symbol count.
- `signaling_plane_data`: random access, measurement events, handover measurement configs, A2/A3/A5 events.
- `traffic_data`: cell-level PRB, interference, throughput, weak coverage ratio, TA ratio, CCE utilization, CCE allocation success.
- `mr_data`: serving and neighbor RSRP around poor throughput users.

API tools from `Wireless_Troubleshooting/server.py`:

- Retrieval: `get_throughput_logs`, `get_kpi_data`, `get_mr_data`, `get_cell_info`, `get_all_cells_pci`.
- Time/cell facts: serving PCI, RSRP, SINR, RB allocation, user/cell location, neighboring cells and RSRP, signaling logs.
- Geometry/simulation: mainlobe judgment, horizontal angle, tilt angle, pathloss, overlap ratio, antenna gain optimization.

### Wireless_Troubleshooting Pipeline

```text
TrackAController.solve(task)
  -> WirelessDataProvider.load(task)
  -> WirelessFeatureExtractor.extract()
  -> WirelessOptionParser.parse_options()
  -> WirelessOptionScorer.score_each_option()
  -> Optional Qwen adjudication on top candidates
  -> TrackAAnswerFormatter.normalize()
```

### Wireless Features To Extract

Per scenario:

- Poor-throughput timestamps and UE positions.
- Serving PCI sequence around poor-throughput points.
- Serving RSRP/SINR/throughput/RB/MCS/BLER/CCE values.
- Strong neighboring cells and RSRP deltas.
- Whether a strong neighbor is missing from configured neighbor relations.
- Handover events and threshold configs from signaling data.
- Serving and neighbor cell azimuth, tilt, power, PDCCH symbols.
- User-to-cell horizontal angle, tilt angle, pathloss, mainlobe status.
- KPI anomalies: PRB utilization, interference, CCE utilization, allocation success, weak coverage ratio.
- MR consistency with drive-test observations.
- Antenna-gain simulation deltas for candidate azimuth/tilt changes.

### Option Scoring Rules

Each option label is parsed into an action family:

- `add_neighbor`
- `increase_power`
- `decrease_power`
- `adjust_azimuth`
- `tilt_down`
- `tilt_up`
- `threshold_a2_a5`
- `a3_offset_increase`
- `a3_offset_decrease`
- `pdcch_symbols`
- `server_or_transmission`
- `insufficient_data`

Initial deterministic scoring:

- Choose `add_neighbor` when a strong neighbor appears in MR/user-plane/signaling but is missing from configured neighbor relations.
- Choose `adjust_azimuth` when the UE is outside or near the edge of a mainlobe and gain simulation improves RSRP for the named cell.
- Choose `tilt_down` or `tilt_up` when tilt geometry/pathloss and gain simulation support the direction.
- Choose `increase_power` when coverage is weak, interference/overlap is acceptable, and the named cell serves or should serve the UE.
- Choose `decrease_power` when overlap/interference is high or the cell is over-covering.
- Choose `threshold_a2_a5` when inter-frequency measurement thresholds block needed inter-frequency handover.
- Choose `a3_offset_*` when A3 event evidence shows handover is too sticky or too aggressive.
- Choose `pdcch_symbols` when CCE allocation/failure evidence points to control-channel pressure.
- Choose `server_or_transmission` when radio metrics are healthy but throughput remains poor.
- Choose `insufficient_data` only when required data sources are absent or contradictory.

Qwen's Wireless_Troubleshooting role:

- Review top 4-8 scored options.
- Check whether selected options match the requested single/multi answer mode.
- Return strict JSON:

```json
{
  "selected": ["C3"],
  "rejected": [{"id": "C5", "reason": "..."}],
  "evidence_summary": "...",
  "confidence": 0.84
}
```

Final formatting:

- Single answer: exactly one valid option ID.
- Multi-answer: 2-4 valid option IDs, sorted by numeric suffix, joined with `|`.
- No `\boxed{}` in `result.csv`.

## IP_Network_Troubleshooting Controller

IP_Network_Troubleshooting is not a generic chat problem. It is a network command-reconstruction problem with strict output formats and sequential API calls.

### IP_Network_Troubleshooting API Contract

Remote Phase 2 endpoint:

```text
POST /ip/api/agent/execute
```

Local endpoint:

```text
POST /api/agent/execute
```

Required body:

```json
{
  "device_name": "AGG_SW_01",
  "command": "display current-configuration",
  "question_number": "34"
}
```

Server responses include success, simulated syntax errors, no-permission errors, missing device errors, and missing cache/file errors. These are evidence.

Execution policy:

- Inside one question: strictly sequential tool calls.
- Remote Phase 2 says only one concurrent request per token, so the HTTP client uses a global semaphore of 1 for IP_Network_Troubleshooting remote mode.
- Batch workers may still prepare prompts/parsing concurrently, but they must serialize actual CLI requests.
- Respect the 500 calls per `question_number` limit; practical target should be under 80 calls, ideally under 40 for path/topology questions.

### IP_Network_Troubleshooting Question Types

`QuestionClassifier` should detect:

- `topology_restore`: restore UP link connections for a target node.
- `path_query`: output node path using `->`.
- `l2_forwarding_paths`: output full physical outbound port paths for L2 forwarding.
- `fault_localization`: output `node;destination-IP;fault-reason` or `node;port;fault-reason`.

Detection uses regexes over question text:

- Topology restore: `planning data`, `restore`, `UP interfaces`, `link connections`, `supplement`.
- Path query: `Path from`, `addressing`, `service path`, `routes to`.
- L2 forwarding: `restore all L2 forwarding paths`, `physical outbound port`.
- Fault localization: `routing faults`, `port faults`, `fault-reason`, `fault reason`.

### IP_Network_Troubleshooting Command Catalog

Command families come from the readmes and IP_Network_Troubleshooting skill files:

- Infrastructure: config, logs, alarms, memory, LLDP.
- L2: interface brief/description, link aggregation, VLAN, MAC, STP.
- L3: IP/IPv6 interfaces, ARP/ND, routes, VPN instances, OSPF, BGP.
- Advanced: VXLAN, VRRP, BFD, DHCP, SRv6.
- Phase 2 additions: Linux `ip addr`, `ip neigh show dev eth0`, `ip route show`, `ifconfig`; Huawei firewall/NAT/security-policy/zone/session commands; richer BGP/MPLS/ISIS-like fault checks where supported by the README.

Each command helper returns a vendor-specific command string. The low-level tool remains `run_cli_command`.

### IP_Network_Troubleshooting Pipeline

```text
TrackBController.solve(task)
  -> QuestionClassifier.classify()
  -> DeviceSeedExtractor.extract_devices_ips_ports()
  -> CommandPlanner.initial_plan()
  -> SequentialCliExecutor.run()
  -> CliParser.parse_outputs()
  -> TopologyGraph.update()
  -> Task-specific solver
  -> Optional Qwen adjudication/format repair
  -> TrackBAnswerFormatter.normalize()
```

### Topology Restore Solver

Goal: output lines like:

```text
Gamma-Aegis-01(GE1/0/1)->Gamma-Axis-01(GE1/0/2)
```

Plan:

1. Extract target device and candidate neighbor list from the question.
2. Try target LLDP and interface brief first if target can be queried.
3. If target cannot be queried, query LLDP on candidate neighbors.
4. Query interface description for ambiguous ports.
5. Query ARP tables on local and remote candidates when description and ARP disagree.
6. Prefer ARP-derived port information over description when the question says so.
7. Include only links whose target-side interface is UP.
8. Format exactly, no spaces around `->`, no blank lines.

### Path Query Solver

Goal: output one line of node names connected by `->`.

Plan:

1. Extract source node, destination node/IP/interface, and any constraints.
2. Build topology graph from LLDP/interface descriptions.
3. Query source route table for destination prefix/next hop.
4. Resolve next-hop MAC/port via ARP/MAC if needed.
5. Traverse L3 path through route tables and L2 path through MAC/LLDP.
6. Use BFS/Dijkstra over observed topology with route-derived next-hop constraints.
7. Produce exact path string with no extra whitespace.

### L2 Forwarding Path Solver

Goal: output full physical outbound-port connection information for all paths.

Plan:

1. Extract source device, target device, and destination IP.
2. Query MAC table, VLAN, interface brief/description, LLDP, ARP, and route/VRF as needed.
3. Build per-hop physical interface path.
4. Enumerate equal-cost or redundant paths if the question asks for all paths.
5. Preserve the required format from the question.

### Fault Localization Solver

Goal:

```text
fault-node;destination-IP;fault-reason
fault-node;fault-port;fault-reason
```

Plan:

1. Parse the allowed fault-reason lists from the question.
2. Extract exclusions, such as "Do not look for faults on Core_SW_02".
3. Seed devices and destinations from the question.
4. Collect only commands relevant to named protocols and possible fault classes.
5. Apply deterministic fault rules before asking Qwen.

Fault rule examples:

- `shutdown`: interface brief/config shows administratively down for required path port.
- `interface IP error`: interface IP/mask does not match expected subnet or route/ARP relationship.
- `missing static route`: route table lacks required destination/prefix and config lacks static route.
- `static route error`: static route exists but points to wrong next hop/interface.
- `blackhole route`: route table/config has discard/null/blackhole route for destination.
- `ARP configuration error`: ARP table/static ARP points to wrong MAC/interface.
- `Layer 3 loop`: route next-hop chain revisits a device.
- `OSPF configuration error`: neighbor missing/down, OSPF route absent, LSDB mismatch.
- `BGP configuration error`: BGP peer/EVPN/VPNv4 route absent or inconsistent.
- `VXLAN configuration error`: tunnel/VNI/peer evidence absent or wrong.
- `L3VPN/L2VPN configuration error`: VPN instance, route distinguisher/target, or VPN route missing.
- `SRV6-Policy tunnel planning error`: SRv6 policy/SID path does not match planned forwarding.
- `NAT ... missing/error`: NAT policy/interface attributes absent when required, but honor "NAT not planned" exclusions.
- `security policy rule not permitting corresponding users`: security policy/session evidence denies or omits needed flow.
- `global STP not enabled` / `port STP not enabled`: STP global/interface status missing where required.

Qwen's IP_Network_Troubleshooting role:

- Consume compact parsed facts and candidate faults/paths.
- Resolve ambiguity.
- Return exactly the requested final string plus optional JSON diagnostics for trace.

The final formatter strips diagnostics from the submitted answer.

## Tool Registry

Tool registry should expose a small set of functions to the model:

Wireless_Troubleshooting tools:

- `get_wireless_summary`
- `get_cell_detail`
- `simulate_antenna_adjustment`
- `score_track_a_options`

IP_Network_Troubleshooting tools:

- `run_cli_command`
- `get_known_command_family`
- `summarize_device`
- `build_topology_graph`
- `find_path`
- `detect_fault_candidates`

The model should not receive dozens of raw server endpoints. The controller can call raw tools deterministically and expose compact higher-level tools to Qwen.

## Prompt Strategy

### System Prompt

Keep it short and invariant:

```text
You are rcAgent, a telecom RCA agent. Use only provided evidence. Do not invent device state, telemetry, routes, neighbors, or command output. Return exactly the requested answer format. Use Qwen3.5-35B-A3B as the only model runtime.
```

### Wireless_Troubleshooting Adjudication Prompt

Inputs:

- Task description.
- Options.
- Extracted wireless feature summary.
- Deterministic option scores.

Output strict JSON:

```json
{
  "selected": ["C8", "C11"],
  "support": [{"id": "C8", "evidence": "..."}],
  "confidence": 0.0
}
```

### IP_Network_Troubleshooting Planning Prompt

Inputs:

- Question text.
- Classified task type.
- Known command catalog.
- Already collected evidence summary.
- Remaining command budget.

Output strict JSON:

```json
{
  "next_commands": [
    {"device_name": "Gamma-Axis-01", "command": "display lldp neighbor brief", "why": "..."}
  ],
  "stop": false,
  "reason": "..."
}
```

The controller validates every command against the catalog before execution.

### IP_Network_Troubleshooting Final Prompt

Inputs:

- Question text.
- Parsed evidence.
- Candidate answer(s).
- Required format constraints.

Output:

```json
{
  "answer": "A->B->C",
  "evidence": "...",
  "confidence": 0.0
}
```

## Result And Trace Output

Final combined CSV:

```csv
ID,Wireless_Troubleshooting,IP_Network_Troubleshooting
80e3aa96-815d-4683-980c-16db42eab0ef,C8|C11,
535afb0d-fa81-419b-9bcc-b456d032df5d,,Gamma-Aegis-01(GE1/0/1)->...
```

If solving only one track, preserve the placeholder or blank behavior required by the submission template.

Trace output:

```text
traces/
  <scenario_id>.jsonl
  run_summary.json
```

Trace must include:

- Task envelope.
- Model prompt hashes or compact prompt text.
- Model outputs.
- Tool calls and arguments.
- Tool responses or response hashes for large outputs.
- Parsed evidence.
- Candidate answers.
- Final answer.
- Timing and call counts.

## Development And Evaluation Plan

### Phase 1 Build Order

1. Implement loaders, result writer, trace writer, and TaskEnvelope.
2. Implement Wireless_Troubleshooting deterministic wireless feature extraction and option scoring.
3. Implement Wireless_Troubleshooting Qwen adjudication and answer formatter.
4. Implement IP_Network_Troubleshooting CLI adapter and command catalog.
5. Implement IP_Network_Troubleshooting topology restore solver.
6. Implement IP_Network_Troubleshooting path solver.
7. Implement IP_Network_Troubleshooting fault-localization rules.
8. Add Qwen planning/adjudication only where deterministic solvers are uncertain.

### Local Evaluation

Wireless_Troubleshooting:

- Use public `answer` fields only for scoring.
- Score single and multi answers with IOU.
- Report per-action-family confusion.

IP_Network_Troubleshooting:

- Use public Phase 1/2 labels if available externally; public files here do not include answers.
- Validate formatting mechanically.
- Replay traces to inspect exact command counts and latency.

### Performance Targets

Wireless_Troubleshooting:

- 0-2 model calls per question.
- Prefer direct data parsing over repeated server calls when local data is available.

IP_Network_Troubleshooting:

- Topology restore: under 40 CLI calls.
- Path query: under 60 CLI calls.
- Fault localization: under 120 CLI calls for complex Phase 2 questions, with early stop when evidence is conclusive.
- Always under 15 minutes per question.

## Final Implementation Defaults

- `MAX_MODEL_CALLS_A = 2`
- `MAX_MODEL_CALLS_B = 6`
- `MAX_TOOL_CALLS_A = 25`
- `MAX_TOOL_CALLS_B = 120`
- `TRACK_B_HTTP_CONCURRENCY = 1`
- `TRACK_B_BATCH_WORKERS = 2` only when local/server rules allow it.
- `MODEL_TEMPERATURE = 0.1` for adjudication and final formatting.
- `MODEL_TEMPERATURE = 0.0` for answer repair.
- `TRACE_RAW_OUTPUT_LIMIT_CHARS = 12000`, with full raw output hash when truncated.

## Acceptance Criteria

- `main.py` reads Wireless_Troubleshooting and IP_Network_Troubleshooting `test.json` files and writes the combined CSV format.
- Wireless_Troubleshooting answers are valid option IDs and sorted for multi-answer outputs.
- IP_Network_Troubleshooting answers exactly obey each question's requested line and delimiter format.
- IP_Network_Troubleshooting CLI calls are sequential per question and globally serialized in remote mode.
- Every final answer has a trace file with evidence provenance.
- No code path instantiates or falls back to a second model.
