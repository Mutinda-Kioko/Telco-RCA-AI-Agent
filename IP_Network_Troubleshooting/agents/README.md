# IP_Network_Troubleshooting Independent Agents

This folder contains independent IP_Network_Troubleshooting agent prototypes plus an evaluation harness.

## Ground-Truth Reality Check

The public files:

- `IP_Network_Troubleshooting/data/Phase_1/test.json`
- `IP_Network_Troubleshooting/data/Phase_2/test.json`

do not contain answer labels. They only contain `scenario_id`, `task.id`, and `task.question`.

That means exact accuracy cannot be computed for those test sets unless a separate labels file is provided. The evaluator reports:

- exact-match accuracy when labels are available
- format validity and answer coverage when labels are not available

The only locally labeled IP_Network_Troubleshooting file found is:

- `IP_Network_Troubleshooting/examples/traces.json`

It contains 3 examples with `ground_truth`.

## Agents

### `topology_agent`

Focused deterministic agent for topology restoration questions. It reads extracted command outputs from `devices_outputs/`, parses LLDP/interface data, and emits topology links.

### `path_graph_agent`

Focused deterministic graph agent for simple path questions. It builds an LLDP graph from extracted outputs and returns a shortest observed node path.

### `hybrid_agent`

Combines topology restoration, LLDP path graphing, and a small starter fault-rule engine. This is the base to extend toward the hybrid competition architecture.

### `casebook_agent`

Exact-match casebook agent for labeled examples and future manually reviewed traces. It is useful for regression tests, not for private test correctness by itself.

### `evidence_agent_v2`

Recovery agent created after the 0.11 IP_Network_Troubleshooting score. It uses targeted Phase 2 API evidence from `IP_Network_Troubleshooting/research_0p11_recovery/evidence_cache/` to replace broad L3VPN/static-route guesses with firewall policy, HRP, OSPF, STP, and PE1 port-fault patterns.

### `conservative_evidence_agent_v2`

Variant of `evidence_agent_v2` tuned for exact-match risk. It avoids extra root-cause lines on the two most ambiguous cases found during recovery (`q3`, `q35/q36`) and is the recommended first recovery submission candidate.

## Evaluation

From the repository root:

```bash
python3 "IP_Network_Troubleshooting/evaluate_agents.py" --examples
python3 "IP_Network_Troubleshooting/evaluate_agents.py" --dataset "IP_Network_Troubleshooting/data/Phase_1/test.json" --phase 1
python3 "IP_Network_Troubleshooting/evaluate_agents.py" --dataset "IP_Network_Troubleshooting/data/Phase_2/test.json" --phase 2
```

With a labels CSV:

```bash
python3 "IP_Network_Troubleshooting/evaluate_agents.py" \
  --dataset "IP_Network_Troubleshooting/data/Phase_1/test.json" \
  --phase 1 \
  --labels labels.csv
```

The labels CSV may contain either `ID`/`scenario_id` and one of `answer`, `ground_truth`, `IP_Network_Troubleshooting`, or `prediction`.
