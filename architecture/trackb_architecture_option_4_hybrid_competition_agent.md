# IP_Network_Troubleshooting Architecture Option 4: Hybrid Competition Agent

## Summary

This architecture combines the deterministic graph/rule engine, a bounded Qwen planner/adjudicator, and a casebook of recipes and prior trace summaries. It is the most balanced option for a final competition system.

The deterministic layer owns evidence gathering, parsing, graph construction, rule application, and answer validation. Qwen3.5-35B-A3B is used where judgment helps: ambiguous classification, command-plan repair, candidate adjudication, and strict final formatting. The casebook provides efficient recipes and similar-case hints without replacing live evidence.

## Design Principles

1. Evidence first.
2. Deterministic before generative.
3. Model only where ambiguity remains.
4. Exact formatting is a hard gate.
5. Every final answer must be traceable to observed evidence.
6. Command budgets and time budgets are enforced by code, not prompt text.

## High-Level Architecture

```text
main.py
  -> RunConfig
  -> DatasetLoader
  -> TrackBRunner
       -> CasebookRetriever
       -> QuestionClassifier
       -> EntityExtractor
       -> EvidencePlanner
       -> SequentialCliClient
       -> ParserRegistry
       -> EvidenceStore
       -> TopologyGraph
       -> ForwardingGraph
       -> SolverRouter
            -> TopologyRestoreSolver
            -> SimplePathSolver
            -> PhysicalPathSolver
            -> FaultLocalizationSolver
       -> QwenAdjudicator
       -> AnswerFormatter
       -> TraceWriter
  -> ResultWriter
```

## Package Layout

```text
IP_Network_Troubleshooting/
  main.py
  trackb/
    __init__.py
    config.py
    dataset.py
    runner.py
    model_client.py
    prompts.py
    trace.py
    results.py
    cli_client.py
    command_catalog.py
    question_classifier.py
    entity_extractor.py
    evidence_store.py
    evidence_planner.py
    answer_formatter.py
    parser_registry.py
    parsers/
      config.py
      interfaces.py
      lldp.py
      arp_nd.py
      mac.py
      routes.py
      stp.py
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
      l2_faults.py
      protocol_faults.py
      firewall_faults.py
    casebook/
      retrieval.py
      recipes.py
      store.py
```

## Runtime State

```python
class InvestigationState:
    question_id: str
    scenario_id: str
    question_text: str
    task_type: str
    output_contract: OutputContract
    entities: ExtractedEntities
    excluded_devices: set[str]
    command_budget: int
    model_budget: int
    evidence: EvidenceStore
    topology: TopologyGraph
    forwarding: ForwardingGraph
    candidates: list[AnswerCandidate]
    trace: TraceWriter
```

## Evidence Planning

The planner is layered.

### Layer 1: Recipe Plan

Use casebook recipes keyed by task family.

Example:

- topology restore with target query allowed: target LLDP, target interface brief, optional descriptions.
- topology restore with target query denied: candidate neighbor LLDP, candidate interface brief, descriptions.
- simple path: destination IP interface, source route, next-hop resolution, repeat.
- fault localization with named faulty node: config/interface/route/ARP first on named node.
- firewall policy question: config, security-policy, ACL, zone, NAT/session evidence.

### Layer 2: Deterministic Expansion

Add commands based on entities:

- destination IP implies route-table and ARP checks.
- named `Vlanif` implies VRRP/STP/VLAN checks.
- `NAT` or firewall wording implies security/NAT commands.
- `physical outbound` implies interface description, LLDP, MAC, VLAN, STP, and aggregation.

### Layer 3: Qwen Repair

Ask Qwen for next commands only if:

- classifier confidence is low,
- route traversal reaches an unknown next hop,
- multiple candidates remain with equal evidence,
- all deterministic plans fail due no-permission/missing-resource responses.

The controller still validates every command.

## Evidence Store

Facts are immutable and provenance-linked:

```python
class EvidenceFact:
    kind: str
    device: str
    object_id: str
    value: dict
    source_command: str
    status: str
    confidence: float
```

Raw output is stored in trace with:

- command arguments
- response status
- elapsed time
- SHA-like hash
- truncated text

## Solver Router

```text
topology_restore -> TopologyRestoreSolver
simple_path -> SimplePathSolver
physical_path / l2_forwarding -> PhysicalPathSolver
fault_localization -> FaultLocalizationSolver
unknown -> Qwen-assisted deterministic fallback
```

## Candidate Ranking

Each answer candidate should carry:

```python
class AnswerCandidate:
    answer: str
    source: Literal["rule", "graph", "qwen", "casebook_hint"]
    supporting_facts: list[EvidenceFact]
    contradicting_facts: list[EvidenceFact]
    confidence: float
    command_count: int
```

Ranking:

1. Valid output format.
2. Supported by live evidence.
3. No contradiction from direct evidence.
4. More specific fault reason preferred over generic reason.
5. Fewer assumptions.
6. Lower command count only after correctness confidence.

## Model Calls

Default model budget:

```text
classification repair: 0-1
planning repair: 0-2
candidate adjudication: 0-1
final answer repair: 0-1
```

Typical target:

```text
0-2 model calls per question
```

The final prompt should ask for strict JSON:

```json
{
  "answer": "Node;IP;reason",
  "why_supported": ["fact-id-1", "fact-id-2"],
  "confidence": 0.0
}
```

Only `answer` is written to `result.csv`.

## Command Budgets

Recommended defaults:

```text
topology_restore: 40
simple_path: 60
physical_path: 100
fault_localization: 120
hard_cap_any_question: 160
```

Remote mode:

```text
global_http_concurrency: 1
batch_workers: 1 or 2 depending on rules
per_request_timeout_s: 30
per_question_timeout_s: 540
```

## Output Contracts

Represent output format explicitly:

```python
class OutputContract:
    kind: str
    line_separator: str
    field_separator: str | None
    path_separator: str | None
    include_ports: bool
    port_style: Literal["as_seen", "full_gigabit", "question_style"]
    allow_multiple_lines: bool
```

The formatter checks every candidate against the contract before submission.

## Development Strategy

Build in this order:

1. Shared runtime: config, dataset loader, trace writer, result writer.
2. CLI client and command catalog.
3. Parser registry and high-value parsers.
4. Output contract extractor and answer formatter.
5. Topology graph and topology restore solver.
6. Simple path solver.
7. Fault rules for shutdown/static route/ARP/interface IP/blackhole.
8. Physical path solver.
9. Firewall/NAT/security/Linux parser extensions for Phase 2.
10. Qwen adjudicator.
11. Casebook retrieval.

## Testing Strategy

Unit tests:

- parser fixtures from extracted Phase 1 outputs
- output-contract parser fixtures from Phase 1/2 questions
- answer formatter tests for whitespace and delimiter strictness

Integration tests:

- local server smoke test on one topology restore question
- local server smoke test on one path question
- local server smoke test on one fault example
- replay `IP_Network_Troubleshooting/examples/traces.json`

Operational tests:

- enforce no concurrent CLI calls inside a question
- assert trace is written on failure/timeout
- assert command count is below family budget
- assert no second model runtime is configured

## Strengths

- Best balance of accuracy, robustness, and speed.
- Deterministic enough for exact-match scoring.
- Flexible enough for Phase 2/3 wording and command-surface expansion.
- Traceable and debuggable.
- Supports future fine-tuning data generation from traces.

## Weaknesses

- More moving parts than a pure deterministic or pure ReAct system.
- Requires careful boundaries between prior hints and live evidence.
- Initial implementation takes longer.

## Recommendation

This is the recommended final architecture. Build Option 1 first as the core, then add the controlled model loop from Option 2 and the casebook hints from Option 3.

