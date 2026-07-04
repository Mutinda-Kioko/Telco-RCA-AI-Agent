# RCA Super-Agent Architecture

## Sources Reviewed

- `info.md`
- `data.md`
- `Wireless_Troubleshooting/README.md`
- `Wireless_Troubleshooting/data/Phase_1/README.md`
- `Wireless_Troubleshooting/main.py`
- `Wireless_Troubleshooting/server.py`
- `IP_Network_Troubleshooting/README.md`
- `IP_Network_Troubleshooting/data/Phase_1/README.md`
- `IP_Network_Troubleshooting/server.py`
- `IP_Network_Troubleshooting/agent/evaluate_openclaw.py`
- `IP_Network_Troubleshooting/agent/skills/l2_link/SKILL.md`
- `IP_Network_Troubleshooting/agent/skills/l3_route/SKILL.md`
- `IP_Network_Troubleshooting/agent/skills/adv_tunnel/SKILL.md`
- `IP_Network_Troubleshooting/agent/skills/infra_maintenance/SKILL.md`
- OpenSRE and Hermes source files summarized in the companion architecture documents.

## Goal

Build a lean, single-model telco RCA agent for the Telco Troubleshooting Agentic Challenge. The agent should combine OpenSRE's structured RCA workflow with Hermes Agent's robust single-agent tool runtime.

The final system must solve both tracks unless later narrowed:

- Wireless_Troubleshooting: wireless troubleshooting and optimization through FastAPI simulation tools.
- IP_Network_Troubleshooting: IP network RCA through read-only CLI simulation across Huawei, Cisco, and H3C devices.

The model runtime is exactly one OpenAI-compatible `Qwen3.5-35B-A3B` endpoint. There is no model router, no fallback model, no mixture-of-agents, and no subagent delegation.

## Challenge Constraints

- Wireless_Troubleshooting answers are option IDs such as `C3` or sorted multi-answer strings such as `C3|C5|C11`.
- Wireless_Troubleshooting scoring uses intersection over union for answer sets.
- IP_Network_Troubleshooting answers must exactly match ground truth.
- IP_Network_Troubleshooting requires sequential tool calls within a single problem.
- IP_Network_Troubleshooting batch concurrency is capped at 2 problems.
- Phase 3 requires a runnable submission with `main.py`, `result.csv`, and execution traces.
- Speed matters: answers above 15 minutes receive zero time-discounted score.

## High-Level Architecture

```text
main.py
  -> DatasetLoader
  -> TaskEnvelope
  -> RCAAgent
       -> StaticSkillLibrary
       -> ToolRegistry
            -> TrackAApiAdapter
            -> TrackBCliAdapter
            -> LocalParseAndFormatTools
       -> InvestigationState
       -> EvidenceStore
       -> TraceWriter
  -> ResultWriter
```

The agent is a graph-shaped controller implemented in normal Python. It does not need LangGraph as a runtime dependency, but it should keep OpenSRE's node boundaries so the implementation stays testable.

## Core Interfaces

### TaskEnvelope

Normalized task wrapper created before solving.

Fields:

- `scenario_id`: challenge scenario identifier when present.
- `track`: `A` or `B`.
- `question_id`: `task.id` when present.
- `question_text`: normalized prompt text.
- `options`: Wireless_Troubleshooting answer options, if present.
- `expected_format`: `single_choice`, `multi_choice`, or `free_text`.
- `server_context`: Wireless_Troubleshooting scenario ID header or IP_Network_Troubleshooting `question_number`.
- `time_budget_s`: default less than 900 seconds.
- `max_model_calls`: per-problem cap.
- `max_tool_calls`: per-problem cap.

### InvestigationState

Challenge-focused RCA state.

Fields:

- `task`: the `TaskEnvelope`.
- `messages`: OpenAI-format model messages.
- `planned_actions`: next evidence actions.
- `plan_rationale`: model or controller rationale.
- `evidence`: compact evidence summary.
- `raw_observations`: references to raw tool results.
- `tool_results`: ordered tool call records.
- `diagnosis`: root cause, causal chain, and confidence.
- `answer_candidates`: candidate final answers with support.
- `validated_claims`: facts supported by evidence.
- `non_validated_claims`: plausible but unsupported claims.
- `loop_count`: bounded investigation loop count.
- `trace_events`: append-only trace metadata.

### ToolRegistry

Small registry inspired by Hermes and OpenSRE.

Responsibilities:

- Store OpenAI-compatible tool schemas.
- Filter tools by track and phase.
- Coerce arguments according to JSON schema.
- Dispatch calls to adapters.
- Enforce IP_Network_Troubleshooting sequential execution.
- Return structured tool results with success, error, raw output, parsed facts, and provenance.

Tool groups:

- `track_a_wireless`: API tools exposed by Wireless_Troubleshooting `/tools`.
- `track_b_cli`: low-level `run_cli_command(device_name, command, question_number)`.
- `track_b_command_helpers`: optional helpers that map skill actions to vendor commands.
- `answer_tools`: validate and normalize Wireless_Troubleshooting option strings and IP_Network_Troubleshooting free-text answers.

### EvidenceStore

Append-only evidence layer.

Stores:

- Raw API responses.
- Raw CLI outputs.
- Parsed KPI/MR/user-plane facts.
- Parsed interface, LLDP, route, OSPF, BGP, VXLAN, SRv6, alarm, log, and memory facts.
- Command errors and permission errors.
- Provenance linking each fact to tool name, arguments, timestamp, and trace event ID.

### TraceEvent

JSONL event record used for debugging and submission traces.

Fields:

- `event_id`
- `scenario_id`
- `track`
- `question_id`
- `type`
- `timestamp`
- `elapsed_ms`
- `model_call_index`
- `tool_call_index`
- `payload`

Event types:

- `task_loaded`
- `skills_loaded`
- `model_call`
- `plan_actions`
- `tool_call`
- `tool_result`
- `evidence_update`
- `diagnosis`
- `answer_validation`
- `final_answer`
- `error`

## RCA Flow

### 1. Ingest And Normalize

Load test JSON, detect track, and create a `TaskEnvelope`.

For Wireless_Troubleshooting:

- Use `scenario_id` for the `X-Scenario-Id` header.
- Combine task description and options into model-visible text.
- Set output mode to option ID or sorted option ID list.

For IP_Network_Troubleshooting:

- Use `task.id` as `question_number`.
- Use `task.question` as question text.
- Set output mode to exact free-text answer.

### 2. Load Static Telco Skills

Load only relevant static skill summaries into the prompt.

Wireless_Troubleshooting skill families:

- Wireless throughput triage.
- Serving and neighboring cell analysis.
- RSRP/SINR/pathloss/mainlobe checks.
- Antenna azimuth and tilt optimization.
- KPI/MR comparison and answer formatting.

IP_Network_Troubleshooting skill families:

- `infra_maintenance`: config, logs, alarms, memory, LLDP.
- `l2_link`: interface, aggregation, VLAN, MAC, STP.
- `l3_route`: IP interfaces, ARP/ND, routes, OSPF, BGP EVPN/VPNv4.
- `adv_tunnel`: VXLAN, VRRP, BFD, DHCP, SRv6.

Skills are procedural context only. They are not self-modifying memory.

### 3. Plan Evidence Actions

Use one model call to produce a compact plan:

- Identify task type.
- Identify likely evidence sources.
- Choose a bounded action list.
- State why each action is needed.
- Stop early if the answer is directly derivable from the question.

The planner follows OpenSRE's evidence-first style but uses challenge-specific actions. Empty plans get deterministic fallbacks:

- Wireless_Troubleshooting fallback: fetch throughput logs, KPI/MR data, serving cell facts, neighbor cell facts.
- IP_Network_Troubleshooting fallback: inspect LLDP/interface brief, routing table, logs/alarms, and protocol-specific command outputs suggested by the question.

### 4. Execute Tools

Wireless_Troubleshooting adapter:

- Fetch tool schemas from `/tools`.
- Dispatch GET requests to Wireless_Troubleshooting endpoints.
- Pass scenario context using `X-Scenario-Id`.
- Capture raw JSON and parsed facts.

IP_Network_Troubleshooting adapter:

- Dispatch POST requests to `/api/agent/execute`.
- Body shape must include:

```json
{
  "device_name": "...",
  "command": "...",
  "question_number": 1
}
```

- Execute commands sequentially per problem.
- Treat syntax errors, no-permission errors, and missing resources as evidence, not only failures.
- Prefer read-only `display` and `show` commands from the provided skills and server whitelist.

### 5. Merge And Parse Evidence

After each tool result:

- Store raw output.
- Extract facts into `EvidenceStore`.
- Summarize only the useful facts back into model context.
- Preserve provenance for every derived fact.

Wireless_Troubleshooting parsers should extract:

- Bad throughput timestamps.
- Serving cell PCI, RSRP, SINR, RB allocation.
- Neighbor PCIs and neighbor RSRP.
- Mainlobe judgment, pathloss, horizontal and tilt angles.
- KPI/MR anomalies.
- Candidate antenna adjustments and expected gain.

IP_Network_Troubleshooting parsers should extract:

- Interface up/down state and descriptions.
- LLDP topology edges.
- VLAN/MAC/STP state.
- IP/IPv6 reachability and routing entries.
- ARP/ND facts.
- OSPF/BGP peer and route state.
- VXLAN, VRRP, BFD, DHCP, SRv6 status.
- Alarm/log/memory anomalies.

### 6. Diagnose

Use one evidence-grounded diagnosis call after enough evidence is collected.

The diagnosis prompt should require:

- Observed facts.
- Candidate hypotheses.
- Evidence that confirms or contradicts each hypothesis.
- Best-supported root cause.
- Missing evidence if uncertain.
- Final answer candidate.

For Wireless_Troubleshooting, diagnosis must map to option IDs. For IP_Network_Troubleshooting, diagnosis must produce the exact requested path, device, interface, fault location, or textual answer.

### 7. Validate And Publish

Run deterministic final validation before writing output.

Wireless_Troubleshooting validation:

- Extract only `C<number>` option IDs.
- Sort ascending by numeric option ID.
- Join multiple answers with `|`.
- Reject IDs not present in options.
- Example valid outputs: `C3`, `C3|C5`, `C5|C9|C11|C20`.

IP_Network_Troubleshooting validation:

- Strip explanation unless the task asks for it.
- Preserve required arrows, interface names, device names, or path strings exactly.
- If the final text contains multiple candidates, choose the one with strongest evidence and record the discarded candidates in trace.

Finally:

- Append final answer to per-scenario trace.
- Write `result.csv`.
- Record aggregate run metadata.

## One-Model Runtime

The runtime is a simplified Hermes-style loop:

```text
while loop_count < max_loops and within_time_budget:
    build compact model context
    call Qwen3.5-35B-A3B
    if tool calls:
        validate and execute tool calls
        append tool results and evidence summary
    else:
        validate final answer
        break
```

Allowed robustness features:

- Retries against the same model endpoint.
- Request timeout handling.
- Tool argument coercion.
- Context summarization.
- Deterministic answer repair.

Not allowed:

- Fallback to another model.
- Model voting.
- Mixture-of-agents.
- Subagent delegation.
- Provider routing.

## Repository Structure For Implementation

Recommended future implementation layout:

```text
agent/
  main.py
  rca_agent.py
  model_client.py
  state.py
  tools/
    registry.py
    track_a_api.py
    track_b_cli.py
    answer_tools.py
  skills/
    wireless.md
    infra_maintenance.md
    l2_link.md
    l3_route.md
    adv_tunnel.md
  evidence/
    store.py
    parsers_track_a.py
    parsers_track_b.py
  tracing.py
  results.py
```

The first runnable submission can be smaller than this, but the boundaries should remain.

## Scoring Strategy

- Prefer fewer model calls by using deterministic parsers and compact evidence summaries.
- Prefer fewer IP_Network_Troubleshooting CLI calls by using skill-guided command selection.
- Stop once answer confidence is high enough and validation passes.
- Use bounded loops to avoid the 15-minute cutoff.
- Cache Wireless_Troubleshooting `/tools` schemas and IP_Network_Troubleshooting command maps per run.
- Use batch concurrency only where allowed, especially max 2 IP_Network_Troubleshooting problems.

## Reused Patterns

From OpenSRE:

- Graph-shaped RCA pipeline.
- Shared investigation state.
- Evidence-first planning.
- Bounded investigation loops.
- Claim validation.
- Diagnosis separated from publishing.

From Hermes:

- Strict tool-calling loop.
- OpenAI-compatible tool schemas.
- Registry/toolset architecture.
- Schema-aware tool argument coercion.
- Session trace persistence.
- Static skill loading.
- Guarded tool execution and timeout handling.
- Context compression for long evidence histories.

## Explicitly Removed Clutter

- Multi-model routing and fallback.
- Messaging gateways.
- Browser automation.
- Cron and automations.
- Plugin marketplace.
- External memory providers.
- TUI/web dashboard.
- Remote deployment code.
- Subagents and delegation.
- General-purpose file editing, shell, image, TTS, and smart-home tools.
- Production remediation actions.

## Acceptance Criteria

- The docs describe a single-model Qwen3.5-35B-A3B architecture.
- The docs cover both Wireless_Troubleshooting and IP_Network_Troubleshooting.
- IP_Network_Troubleshooting tool execution is sequential inside each problem.
- Wireless_Troubleshooting answer examples use `C3` or sorted `C3|C5` style.
- IP_Network_Troubleshooting adapter includes `question_number`, `device_name`, and `command`.
- The final architecture produces `result.csv` and per-question traces.
- The final architecture is a lean design to implement, not a proposal to import OpenSRE or Hermes wholesale.
