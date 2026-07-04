# Hermes Agent Architecture Summary

## Sources Reviewed

- `sources/hermes-agent/README.md`
- `sources/hermes-agent/AGENTS.md`
- `sources/hermes-agent/run_agent.py`
- `sources/hermes-agent/model_tools.py`
- `sources/hermes-agent/tools/registry.py`
- `sources/hermes-agent/toolsets.py`
- `sources/hermes-agent/hermes_state.py`
- `sources/hermes-agent/agent/memory_manager.py`
- `sources/hermes-agent/agent/skill_preprocessing.py`
- `sources/hermes-agent/tools/delegate_tool.py`

## System Purpose

Hermes Agent is a general-purpose, long-running tool-using agent runtime. It is built around a single `AIAgent` class that manages model calls, tool schemas, tool execution, persistent sessions, memory, skills, retries, interrupts, context compression, and multiple user surfaces.

For the telco RCA agent, Hermes is valuable as a runtime pattern rather than as a full product to import. The useful pieces are the strict tool-calling loop, registry-driven tools, toolset filtering, schema-aware argument handling, session traces, static skills, and operational guardrails.

## Agent Runtime Loop

`run_agent.py` defines `AIAgent`. Its `run_conversation()` method is the main loop:

1. Create or resume a session.
2. Add the user message to OpenAI-format message history.
3. Build or reuse the system prompt.
4. Optionally compress context before the model call.
5. Prefetch memory and plugin context when enabled.
6. Call the model with the current messages and available tool schemas.
7. If the model returns tool calls, execute them and append tool result messages.
8. Repeat until the model returns a final answer, an interrupt occurs, or the iteration budget is exhausted.
9. Persist messages, traces, and final response data.

Messages use the common chat format:

```text
system -> user -> assistant(tool_calls) -> tool -> assistant(final answer)
```

The loop includes many robustness features:

- Per-turn retry counters.
- Max iteration and shared iteration budget enforcement.
- Streaming and non-streaming model calls.
- Interrupt handling.
- Stale connection cleanup.
- Context size estimation and compression.
- Provider error handling and retry/fallback logic.
- Tool-call JSON repair and argument sanitization.

For our final agent, the retry and robustness patterns are useful, but the fallback model machinery must be removed because the challenge allows only one base model runtime.

## Tool Registry And Toolsets

Hermes tools self-register through `tools/registry.py`.

Each tool module calls `registry.register(...)` with:

- Tool name.
- Toolset name.
- OpenAI-compatible function schema.
- Handler function.
- Optional availability check.
- Optional environment requirements.
- Description and display metadata.

`model_tools.py` imports built-in self-registering tools, loads plugins, and exposes:

- `get_tool_definitions(...)`: returns filtered tool schemas for the model.
- `handle_function_call(...)`: dispatches tool calls to registered handlers.
- `coerce_tool_args(...)`: coerces string values to schema-declared integer, number, boolean, or array types.
- Toolset maps and availability helpers.

`toolsets.py` groups tools into named bundles such as `web`, `terminal`, `file`, `skills`, `memory`, `session_search`, `clarify`, `code_execution`, and `delegation`. Composite toolsets allow a surface to enable a curated subset instead of exposing everything.

For telco RCA, the same pattern should be used in a much smaller form:

- `track_a_wireless`: Wireless_Troubleshooting API tools from `/tools`.
- `track_b_cli`: one low-level CLI execution tool plus higher-level read-only command helpers.
- `telco_skills`: static skill references for L2, L3, advanced tunnel, infrastructure, and wireless optimization.
- `answer_tools`: deterministic answer extraction and format validation.

## Tool Execution Policy

Hermes has both sequential and safe concurrent tool execution.

In `run_agent.py`, `_should_parallelize_tool_batch()` only parallelizes batches that are independent. It blocks unsafe tool groups and checks file path overlap for path-scoped tools. Agent-level tools such as `todo`, `memory`, `session_search`, `clarify`, and `delegate_task` are intercepted by the agent loop instead of normal registry dispatch.

For the telco challenge:

- IP_Network_Troubleshooting tool calls must be sequential inside one problem.
- Wireless_Troubleshooting can use bounded API calls, but unnecessary parallelism should still be avoided because Phase 3 rewards speed and reliability.
- Batch processing can solve at most 2 IP_Network_Troubleshooting problems concurrently, matching the challenge limit.
- Mutating tools are unnecessary; all challenge tools should be read-only simulation calls plus local parsing/formatting.

## Skills, Memory, And Sessions

Hermes treats skills as procedural context. `agent/skill_preprocessing.py` preprocesses `SKILL.md` content with optional template variables and optional inline shell expansion. Skills can be exposed through slash commands and injected as user-message context.

Hermes also has persistent memory and session search:

- `hermes_state.py` provides a SQLite session store with search support.
- `agent/memory_manager.py` orchestrates built-in memory plus at most one external memory provider.
- Memory can be prefetched into the current user message and synced after turns.

For the telco RCA agent, autonomous long-term memory is not necessary for Phase 3. The useful adaptation is:

- Keep session trace storage for reproducibility.
- Keep static skills as local procedural knowledge.
- Keep optional retrieval over past completed traces as an offline development aid, not as a dependency for final execution.
- Do not use external memory providers.

## Trace And Observability Patterns

Hermes records rich operational context:

- Session IDs.
- Model/provider/platform metadata.
- Tool starts, progress, completions, and failures.
- API call counts.
- Tool-call arguments and results.
- Interrupt and timeout signals.
- Optional trajectories for training and debugging.

The telco agent should reuse this spirit in a simpler trace format:

- One trace file per scenario or question.
- Append-only JSONL events.
- Include model prompts, tool calls, tool outputs, parsed facts, diagnosis, final answer, latency, and API/tool-call counts.
- Preserve enough evidence to debug a wrong answer without replaying the server.

## What To Reuse

- One strict tool-calling loop.
- OpenAI-compatible message and tool schema format.
- Registry-driven tool exposure.
- Toolset filtering by task type.
- Schema-aware argument coercion.
- Guarded tool execution and structured error handling.
- Session and trace persistence.
- Static skill loading and preprocessing.
- Context compression/summarization for long traces.

## What To Drop For This Challenge

- Model/provider router and fallback chain.
- Multiple model providers and model switching.
- Messaging gateway, CLI/TUI/web UI, and platform adapters.
- Browser automation, cron, TTS, image generation, smart home, Discord, and unrelated general tools.
- Plugin marketplace and external memory providers.
- Delegate subagents, kanban workers, and mixture-of-agents.
- File editing and shell execution tools unless needed locally for development outside final solving.
