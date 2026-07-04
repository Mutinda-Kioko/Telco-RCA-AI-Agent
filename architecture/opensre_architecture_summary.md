# OpenSRE Architecture Summary

## Sources Reviewed

- `sources/opensre/README.md`
- `sources/opensre/AGENTS.md`
- `sources/opensre/app/pipeline/graph.py`
- `sources/opensre/app/pipeline/routing.py`
- `sources/opensre/app/state/agent_state.py`
- `sources/opensre/app/nodes/plan_actions/node.py`
- `sources/opensre/app/nodes/plan_actions/plan_actions.py`
- `sources/opensre/app/nodes/investigate/parallel.py`
- `sources/opensre/app/nodes/investigate/merge.py`
- `sources/opensre/app/nodes/root_cause_diagnosis/node.py`
- `sources/opensre/app/nodes/root_cause_diagnosis/prompt_builder.py`
- `sources/opensre/app/tools/base.py`
- `sources/opensre/app/tools/registry.py`

## System Purpose

OpenSRE is an AI SRE framework for production incident investigation. Its core design is not a free-form chat agent; it is a structured RCA pipeline that turns an alert into evidence, evidence into a diagnosis, and diagnosis into a report. The project uses LangGraph to make the investigation flow explicit and repeatable.

For the telco RCA agent, the most valuable part of OpenSRE is this disciplined investigation structure: normalize the incident, resolve evidence sources, plan a bounded set of actions, gather evidence, validate claims, and publish an answer.

## Core Pipeline

The active graph is assembled in `app/pipeline/graph.py` using `StateGraph(AgentState)`.

The investigation path is:

```text
inject_auth
  -> extract_alert
  -> resolve_integrations
  -> plan_actions
  -> investigate_hypothesis
  -> merge_hypothesis_results
  -> diagnose
  -> publish
```

There are optional branches:

- `extract_alert -> END` when the alert is noise.
- `diagnose -> adapt_window -> plan_actions` when more evidence is recommended.
- `diagnose -> opensre_eval -> publish` when offline evaluation is enabled.
- Chat mode uses a separate route through `router`, `chat_agent`, `tool_executor`, and `general`.

The routing layer in `app/pipeline/routing.py` keeps loop control outside the node implementations. It checks mode, noise detection, tool calls, planned actions, and whether investigation should continue. The investigation loop is capped by `MAX_INVESTIGATION_LOOPS`, and it stops when no actions are available or no recommendations remain.

## State Model

`app/state/agent_state.py` defines a single `AgentState` TypedDict for chat and investigation. The investigation fields include:

- Alert/task data: `alert_name`, `pipeline_name`, `severity`, `alert_source`, `raw_alert`, `alert_json`.
- Planning data: `planned_actions`, `plan_rationale`, `retrieval_controls`, `available_sources`, `available_action_names`, `tool_budget`, `plan_audit`.
- Evidence and context: `context`, `evidence`, `executed_hypotheses`, `hypothesis_results`.
- Diagnosis data: `root_cause`, `root_cause_category`, `validated_claims`, `non_validated_claims`, `validity_score`, `causal_chain`, `investigation_recommendations`, `remediation_steps`.
- Runtime and output data: loop count, incident window, masking map, Slack/Discord/Telegram context, report fields, and optional OpenSRE evaluation fields.

This is useful because every node reads and writes a shared, typed state instead of passing ad hoc strings through the pipeline.

## Tool And Evidence Architecture

OpenSRE tools are self-describing investigation actions.

`app/tools/base.py` defines `BaseTool` with validated metadata:

- `name`
- `description`
- `display_name`
- `input_schema`
- `source`
- `use_cases`
- `requires`
- `outputs`
- `retrieval_controls`

Each tool implements or inherits:

- `is_available(sources)`: whether the tool can run for current evidence sources.
- `extract_params(sources)`: how to derive call arguments from available sources.
- `run(...)`: tool-specific execution.

`app/tools/registry.py` auto-discovers modules under `app/tools`, imports tool modules, converts `BaseTool` instances or decorated functions into registered tool entries, and exposes tools by surface such as `investigation` or `chat`.

For telco RCA, this maps cleanly onto:

- Wireless_Troubleshooting API tools discovered from `/tools`.
- IP_Network_Troubleshooting CLI command execution as a single typed tool, plus higher-level command helpers.
- Evidence source labels such as wireless KPI, MR, user-plane logs, signaling logs, topology, device config, routing table, LLDP, OSPF, BGP, VXLAN, and SRv6.

## Planning And Evidence Gathering

The planning node in `app/nodes/plan_actions/node.py` builds an `InvestigationPlan` with:

- `actions`: names of actions to execute.
- `rationale`: why those actions were chosen.
- `retrieval_controls`: optional structured retrieval intent per action.

The underlying planner in `app/nodes/plan_actions/plan_actions.py`:

- Detects available sources.
- Extracts keywords.
- Prioritizes actions under a `tool_budget`.
- Blocks already-executed actions where appropriate.
- Seeds deterministic fallback actions when the LLM returns an empty plan.
- Reroutes when new evidence reveals a better source family.

Parallel fan-out is handled by `distribute_hypotheses` in the routing layer and `node_investigate_hypothesis` in `app/nodes/investigate/parallel.py`. Each planned action executes as an isolated hypothesis result. Then `merge_hypothesis_results` in `app/nodes/investigate/merge.py` folds raw action results into state evidence and clears temporary hypothesis results.

For the telco challenge, the concept is valuable but the execution policy must be track-specific:

- Wireless_Troubleshooting can safely use bounded tool calls to API endpoints.
- IP_Network_Troubleshooting must execute commands sequentially within one problem, because the challenge rules forbid concurrent tool calls inside a single problem.

## Diagnosis And Validation

`app/nodes/root_cause_diagnosis/node.py` performs evidence-grounded diagnosis:

1. Check whether enough evidence exists.
2. Short-circuit clearly healthy cases.
3. Build a diagnosis prompt from state and evidence.
4. Invoke the reasoning LLM.
5. Parse root cause output.
6. Validate claims against evidence.
7. Compute a validity score.
8. Recommend another evidence-gathering loop when important vendor evidence is missing.

`prompt_builder.py` is strongly evidence-oriented. It instructs the model to separate observed facts from inferences, consider alternatives, avoid anchoring, cite allowed evidence sources, and output a structured root cause, category, validated claims, non-validated claims, alternatives, and causal chain.

This is the strongest pattern to reuse for telco RCA: answers should be built from collected evidence, not from the model's first guess.

## What To Reuse

- Explicit RCA graph with bounded loops.
- Shared typed investigation state.
- Evidence-first planning and diagnosis.
- Tool metadata with availability and source labels.
- Plan audit and trace-friendly state updates.
- Claim validation discipline.
- Deterministic fallbacks when planning is empty.
- Final answer publishing separated from diagnosis.

## What To Drop For This Challenge

- Multi-surface chat routing.
- Auth injection and hosted deployment machinery.
- Slack, Discord, Telegram, PagerDuty, Jira, and report delivery.
- Cloud integration catalog for AWS, Grafana, Datadog, Sentry, GitHub, and similar production systems.
- OpenSRE offline evaluation node unless we build a local scorer later.
- Parallel hypothesis execution for IP_Network_Troubleshooting single-problem solving.
- Remediation execution. The challenge asks for answers, not changes to live infrastructure.
