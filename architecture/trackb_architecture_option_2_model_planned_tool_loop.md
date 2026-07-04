# IP_Network_Troubleshooting Architecture Option 2: Qwen-Planned Tool Loop Agent

## Summary

This architecture uses Qwen3.5-35B-A3B as an active planner in a bounded tool loop. The model chooses which CLI commands to execute, consumes compact observations, and iterates until it can produce the final answer.

It is close to the OpenClaw sample-agent style and the Hermes-style tool runtime already described in the repository, but trimmed for IP_Network_Troubleshooting constraints.

## Best Fit

Use this option when:

- We want a fast prototype.
- Question wording may vary enough that fixed classifiers are brittle.
- We expect Phase 3 to introduce unfamiliar device families or fault descriptions.
- We can tolerate somewhat higher command count and more careful prompt/guardrail work.

## High-Level Flow

```text
TaskEnvelope
  -> Static System Prompt
  -> Skill Summaries
  -> Tool Schema: run_cli_command + command helpers
  -> Qwen Planning Call
  -> Validate Commands
  -> Sequential Tool Execution
  -> Parsed Fact Summaries
  -> Qwen Follow-up Planning / Stop Decision
  -> Qwen Final Answer
  -> Deterministic Answer Formatter
  -> TraceWriter
```

## Package Layout

```text
IP_Network_Troubleshooting/
  main.py
  trackb/
    config.py
    runner.py
    state.py
    model_client.py
    prompts.py
    tool_registry.py
    cli_client.py
    command_catalog.py
    command_helpers.py
    parsers.py
    evidence_store.py
    answer_formatter.py
    trace.py
```

## Model Interface

Expose a small tool set to the model:

```text
run_cli_command(device_name, command, question_number)
summarize_device(device_name, question_number, focus)
get_command_for_action(vendor, action, params)
find_known_neighbors(device_name)
validate_answer_format(question, candidate_answer)
```

The model should not be allowed to call arbitrary endpoints or shell commands.

## Planning Prompt

The planning prompt should require strict JSON:

```json
{
  "task_type": "fault_localization",
  "known_entities": {
    "source": "...",
    "destination": "...",
    "destination_ip": "...",
    "excluded_devices": []
  },
  "next_commands": [
    {
      "device_name": "...",
      "command": "...",
      "reason": "..."
    }
  ],
  "stop": false
}
```

Guardrails:

- Maximum commands per planning turn.
- Maximum total command count.
- The controller validates commands against the catalog.
- The controller rejects duplicate calls unless explicitly allowed.
- The controller forces sequential execution.

## Evidence Compression

The model should receive compact parsed facts, not full command outputs.

Example:

```text
Command: Beta-Axis-02 display interface brief
Facts:
- GE1/0/6 phy=*down protocol=down
- GE1/0/5 phy=up protocol=up
- GE1/0/1 phy=up protocol=up
Anomalies:
- GE1/0/6 administratively down
```

Full raw outputs remain in trace files.

## Loop Policy

```text
max_model_turns: 6
max_commands_total: 120
max_commands_per_turn: 8
early_stop_if_valid_answer: true
temperature_for_planning: 0.1
temperature_for_final: 0.0
```

## Deterministic Guardrails

Even though the model plans, deterministic code must:

- classify likely task family as context
- extract output format constraints
- validate commands
- parse command outputs
- track evidence provenance
- reject unsupported claims
- normalize final answer
- strip explanations

## Strengths

- Faster to implement than the full deterministic solver.
- More flexible for novel wording.
- Can use procedural skills directly.
- Naturally produces reasoning traces for debugging.
- Lets Qwen bridge parser gaps during early development.

## Weaknesses

- Higher API call count.
- More risk of repeated or irrelevant commands.
- More risk of verbose or malformed final answers.
- Harder to make deterministic across repeated runs.
- Needs excellent prompt engineering and answer validation.
- Context can grow quickly if evidence summaries are not tight.

## Failure Modes

- Model calls `display eth-trunk` without parameter, causing avoidable syntax errors.
- Model ignores no-permission evidence instead of using fallback paths.
- Model over-investigates after enough evidence exists.
- Model chooses a plausible but unsupported fault reason.
- Model emits a full explanation instead of exact answer.

## Mitigations

- Provide examples from `IP_Network_Troubleshooting/examples/traces.json`.
- Keep a command denylist/allowlist by phase and vendor.
- Add automatic command-family fallbacks.
- Add "stop when candidate answer validates" controller logic.
- Use answer extraction patterns as a final hard gate.
- Store all tool calls and prompt payloads for replay.

## Implementation Milestones

1. Implement model client and prompt templates.
2. Implement tool registry and CLI client.
3. Implement command validation.
4. Implement evidence summaries for common command outputs.
5. Implement answer formatter and validation.
6. Run on 3 labeled examples from `IP_Network_Troubleshooting/examples/traces.json`.
7. Add deterministic fallbacks for topology and path questions.

## Recommendation

This is a good prototype and a useful fallback layer, but it should not be the final architecture alone. It is best combined with Option 1's deterministic parsers and solvers.

