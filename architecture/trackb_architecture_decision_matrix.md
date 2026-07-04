# IP_Network_Troubleshooting Architecture Decision Matrix

## Options

The proposed architectures are:

1. `trackb_architecture_option_1_deterministic_graph.md`
2. `trackb_architecture_option_2_model_planned_tool_loop.md`
3. `trackb_architecture_option_3_casebook_rag.md`
4. `trackb_architecture_option_4_hybrid_competition_agent.md`

## Comparison

| Criterion | Option 1: Deterministic Graph | Option 2: Qwen Tool Loop | Option 3: Casebook RAG | Option 4: Hybrid |
|---|---:|---:|---:|---:|
| Accuracy ceiling | High for covered cases | Medium-high | Support layer only | Highest |
| Speed | High | Medium | High after build | High |
| Command efficiency | High | Medium-low | High | High |
| Robustness to novel wording | Medium | High | Medium | High |
| Robustness to novel protocols | Medium | Medium-high | Medium | High |
| Exact formatting control | High | Medium | Support layer only | High |
| Trace/debug quality | High | Medium | High | High |
| Implementation speed | Medium | High | Medium | Medium-low |
| Engineering complexity | Medium-high | Medium | Medium | High |
| Risk of hallucination | Low | Medium-high | Low if treated as hints | Low-medium |
| Phase 3 suitability | High | Medium | Support only | Highest |

## Recommended Build Path

Build the final system incrementally:

```text
Step 1: Option 1 core
  deterministic CLI client, parsers, graph, output formatter

Step 2: Minimum solver coverage
  topology restore, simple path, shutdown/static-route/ARP/interface-IP faults

Step 3: Option 4 shell
  shared InvestigationState, SolverRouter, EvidenceStore, TraceWriter

Step 4: Option 2 controlled Qwen layer
  classification repair, plan repair, candidate adjudication, final repair

Step 5: Option 3 casebook layer
  recipes, similar traces, topology snapshots, command-plan hints

Step 6: Phase 2 extensions
  firewall, NAT, security-policy, Linux host, physical-path output variants
```

## Minimum Viable Architecture

For the fastest useful implementation, build:

```text
TrackBRunner
SequentialCliClient
CommandCatalog
QuestionClassifier
EntityExtractor
ParserRegistry
TopologyGraph
TopologyRestoreSolver
SimplePathSolver
FaultLocalizationSolver with top 5 rules
AnswerFormatter
TraceWriter
ResultWriter
```

This should solve a meaningful portion of Phase 1 and provide a strong base for Phase 2.

## Recommended Final Architecture

Use Option 4.

Why:

- Exact-match scoring rewards deterministic formatting and rules.
- Phase 2/3 variability rewards a bounded model adjudicator.
- Command-count tie-breakers reward recipes and casebook hints.
- Trace requirements reward structured evidence storage.
- The single-model rule is satisfied by using Qwen3.5-35B-A3B only where the architecture needs a model.

## Key Design Decisions To Lock Early

### 1. Treat Command Errors As Evidence

No-permission, wrong-parameter, missing-resource, and syntax responses should be captured and parsed. The planner should use them to select fallback strategies.

### 2. Separate Live Evidence From Prior Hints

Casebook facts must never masquerade as current observations. The final answer should cite live evidence.

### 3. Use Structured Facts Internally

Avoid passing raw CLI output around as strings after initial parsing. Every parser should emit facts with provenance.

### 4. Make Output Formatting A Typed Contract

The answer formatter should know whether it is producing:

- topology links
- simple node paths
- port-expanded paths
- outbound-interface paths
- routing fault lines
- port fault lines

### 5. Keep Qwen Bounded

The controller, not the prompt, enforces:

- max model calls
- max commands
- command validation
- sequential execution
- timeout
- final answer validation

## Early File Targets

These files should come first:

```text
IP_Network_Troubleshooting/main.py
IP_Network_Troubleshooting/trackb/config.py
IP_Network_Troubleshooting/trackb/dataset.py
IP_Network_Troubleshooting/trackb/cli_client.py
IP_Network_Troubleshooting/trackb/command_catalog.py
IP_Network_Troubleshooting/trackb/trace.py
IP_Network_Troubleshooting/trackb/answer_formatter.py
IP_Network_Troubleshooting/trackb/question_classifier.py
IP_Network_Troubleshooting/trackb/entity_extractor.py
IP_Network_Troubleshooting/trackb/parser_registry.py
IP_Network_Troubleshooting/trackb/parsers/interfaces.py
IP_Network_Troubleshooting/trackb/parsers/lldp.py
IP_Network_Troubleshooting/trackb/parsers/routes.py
IP_Network_Troubleshooting/trackb/parsers/arp_nd.py
IP_Network_Troubleshooting/trackb/graph/topology.py
IP_Network_Troubleshooting/trackb/solvers/topology_restore.py
IP_Network_Troubleshooting/trackb/solvers/simple_path.py
IP_Network_Troubleshooting/trackb/solvers/fault_localization.py
```

## Acceptance Criteria For Architecture Selection

Before implementing deeply, the chosen architecture should satisfy:

- It can run with only Qwen3.5-35B-A3B as model runtime.
- It never executes parallel CLI calls inside one question.
- It can write per-question traces.
- It can solve from local server or remote API.
- It can operate without `devices_outputs.zip`.
- It can validate answer formatting before writing CSV.
- It has a path to support Phase 2 Linux/firewall/NAT/security commands.

