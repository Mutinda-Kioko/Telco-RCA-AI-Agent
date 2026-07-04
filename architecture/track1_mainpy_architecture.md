# Track 1 Main.py Architecture

This document treats Track 1 as Wireless_Troubleshooting: the 5G wireless troubleshooting and optimization track.

## Sources Reviewed

- `info.md`
- `data.md`
- `Wireless_Troubleshooting/README.md`
- `Wireless_Troubleshooting/data/Phase_1/README.md`
- `Wireless_Troubleshooting/data/Phase_2/README.md`
- `Wireless_Troubleshooting/main.py`
- `Wireless_Troubleshooting/server.py`
- `Wireless_Troubleshooting/utils.py`
- `Wireless_Troubleshooting/_types.py`
- `Wireless_Troubleshooting/data/Phase_1/train.json`
- `Wireless_Troubleshooting/data/Phase_1/test.json`
- `Wireless_Troubleshooting/data/Phase_2/test.json`

## Track 1 Constraints

- The base model is `Qwen3.5-35B-A3B`; do not add another model, model router, fallback model, or model voting.
- `main.py` is the agent design surface; `server.py` is the simulator/tool server and must not be modified.
- The output file is `result.csv`.
- Wireless_Troubleshooting standalone output format is `ID,Answer`.
- Combined challenge output format is `ID,Wireless_Troubleshooting,IP_Network_Troubleshooting`; for Track 1-only work, only Wireless_Troubleshooting values should be generated.
- Single-answer questions require one option ID such as `C3`.
- Multi-answer questions require sorted option IDs joined with `|`, such as `C3|C7` or `C5|C9|C11|C20`.
- Wireless_Troubleshooting scoring is answer-set IOU, so partially correct multi-answer sets are useful, but extra low-confidence answers hurt.
- Phase 3 speed matters: under 5 minutes gets full credit, above 15 minutes gets zero time-discounted score.

## Data Observations

Wireless_Troubleshooting is much more structured than a generic agent task.

- Phase 1 train has 2000 scenarios: 1701 single-answer and 299 multiple-answer.
- Phase 1 test has 500 scenarios: 433 single-answer and 67 multiple-answer.
- Phase 2 test has 500 scenarios: 298 single-answer and 202 multiple-answer.
- Phase 1 options are always 22 choices.
- Phase 2 options are always 24 choices.
- Phase 1 JSON includes raw telemetry strings in the `data` object.
- Phase 2 JSON keeps the same shape, but telemetry strings are placeholders saying to use the cloud API.
- The task text is nearly fixed: identify actions to mitigate significant user-throughput degradation during drive testing.

Wireless_Troubleshooting data fields:

- `user_plane_data`
- `network_configuration_data`
- `signaling_plane_data`
- `traffic_data`
- `mr_data`
- `notes`
- `collection_method`

Wireless_Troubleshooting context fields:

- `context.description`
- `context.wireless_network_information.network_type`
- `context.wireless_network_information.num_base_stations`
- `context.wireless_network_information.mobility_scenario`

## Required Main.py Shape

Replace the sample free-form `AgentsRunner` with a Track 1-specific controller. It can live entirely inside `Wireless_Troubleshooting/main.py` first; later we can split modules if useful.

```text
main.py
  -> parse_args()
  -> load_config()
  -> Track1DatasetLoader
  -> Track1Agent
       -> Track1DataProvider
       -> WirelessFeatureExtractor
       -> OptionParser
       -> OptionScorer
       -> QwenAdjudicator
       -> AnswerFormatter
       -> TraceWriter
  -> ResultWriter
```

The key design decision: the model should not wander through server tools. The controller gathers and summarizes evidence deterministically, scores the provided options, then asks Qwen to adjudicate only the top candidates.

## Main Classes

### Track1DatasetLoader

Responsibilities:

- Read a local JSON file passed by CLI, defaulting to the chosen phase test set.
- Yield scenario dictionaries in source order.
- Treat `answer` as evaluation-only if present; never expose it to the solving path.
- Preserve `scenario_id`, `tag`, task description, and options.

Suggested CLI args:

```text
--input_json Wireless_Troubleshooting/data/Phase_2/test.json
--server_url https://124.71.227.61/no
--model_url <openai-compatible-url>
--model_name qwen/qwen3.5-35b-a3b
--api_key_env AGENT_API_KEY
--token_env TRACK_A_TOKEN
--save_dir ./results_track1
--phase auto|1|2|3
--max_samples 500
--use_local_data auto|always|never
--adjudicate true|false
```

### Track1Task

Normalized task object.

```python
class Track1Task:
    scenario_id: str
    tag: str                 # "single-answer" or "multiple-answer"
    description: str
    options: list[Option]
    expected_answer_count: tuple[int, int]
    raw_scenario: dict
```

Rules:

- If `tag == "single-answer"`, expected count is `(1, 1)`.
- If `tag == "multiple-answer"` and task text says "two to four", expected count is `(2, 4)`.
- If Phase 2 says "several appropriate and better", use `(1, 4)` but penalize weak extra answers.

### Track1DataProvider

Dual-source telemetry provider.

Local mode:

- Used when `scenario.data.<field>` contains real pipe-delimited data.
- Parse data directly from JSON strings.
- Fastest path for Phase 1 train/test.

API mode:

- Used when telemetry fields say "Please use the API..." or when `--use_local_data never`.
- Calls server endpoints with `X-Scenario-Id`.
- Compatible with Phase 2 cloud service because it deploys the same endpoints as `server.py`.

Raw server endpoints available to the provider:

- `/config-data`
- `/user-plane-data`
- `/throughput-logs`
- `/get_kpi_data`
- `/get_mr_data`
- `/cell-info`
- `/gnodeb-location`
- `/user-location`
- `/serving-cell-pci`
- `/serving-cell-rsrp`
- `/serving-cell-sinr`
- `/rbs-allocated-to-user`
- `/signaling-plane-event-log`
- `/neighboring-cells-pci`
- `/neighboring-cell-rsrp`
- `/all-cells-pci`
- `/judge_mainlobe`
- `/calculate_horizontal_angle`
- `/calculate_tilt_angle`
- `/calculate_pathloss`
- `/calculate_overlap_ratio`
- `/optimize_antenna_gain`

Implementation note:

- Prefer bulk retrieval endpoints first: config, user-plane, KPI, MR, throughput logs.
- Use point tools only for the most important poor-throughput timestamps and top candidate cells.
- Cache every API response per scenario/tool/args so repeated option scoring does not repeat calls.

### WirelessFeatureExtractor

Converts raw telemetry into compact evidence.

Input tables:

- User-plane table.
- Network configuration table.
- Signaling event table.
- Traffic/KPI table.
- MR table.

Core features:

- Poor-throughput rows: lowest throughput timestamps and percentile thresholds.
- Serving cell sequence around degradation.
- Serving RSRP/SINR/RB/MCS/BLER/CCE values.
- Top neighbor PCIs and neighbor RSRP deltas.
- Missing neighbor relationships compared with configured neighbor list.
- Handover evidence from A2/A3/A5 signaling events.
- Per-cell KPI pressure: PRB utilization, interference, weak coverage ratio, CCE utilization, CCE allocation success.
- MR support: serving/neighbor RSRP and throughput consistency.
- Geometry: user-to-cell angle, tilt, pathloss, overlap ratio.
- Gain simulation for candidate azimuth/tilt changes.

Recommended feature object:

```python
class WirelessEvidence:
    poor_times: list[str]
    serving_cells: dict[int, CellObservation]
    neighbor_cells: dict[int, NeighborObservation]
    config_by_pci: dict[int, CellConfig]
    missing_neighbors: list[tuple[int, int]]
    radio_quality: dict
    capacity_quality: dict
    mobility_quality: dict
    geometry: dict
    simulation: dict
    evidence_notes: list[str]
```

### OptionParser

Parses each option label into a normalized action.

Supported action families observed in Wireless_Troubleshooting:

- `add_neighbor`
- `increase_power`
- `decrease_power`
- `adjust_azimuth`
- `tilt_down`
- `tilt_up`
- `decrease_cov_threshold`
- `increase_a3_offset`
- `decrease_a3_offset`
- `modify_pdcch_symbols`
- `check_server_transmission`
- `insufficient_data`

Normalized option:

```python
class ParsedOption:
    id: str
    label: str
    family: str
    target_cell: str | None       # e.g. "3267908_4"
    target_pci: int | None
    peer_cell: str | None
    delta_value: float | None     # dB, dBm, degree, or symbol count when present
    direction: str | None
```

Phase-specific handling:

- Phase 1 labels often have generic deltas such as "by 4 degrees".
- Phase 2 labels include more explicit values: dB, dBm, degrees, and `2SYM`, `3SYM`, `4SYM`.
- The parser should extract both cell identity and numeric delta when present.

### OptionScorer

Scores every option against extracted evidence.

Each score includes:

```python
class OptionScore:
    option_id: str
    family: str
    score: float
    confidence: float
    positive_evidence: list[str]
    negative_evidence: list[str]
    required_checks: list[str]
```

Scoring rules:

- `add_neighbor`: high score when a strong neighbor appears repeatedly in user-plane/MR/signaling but is missing from configured neighbor relations.
- `adjust_azimuth`: high score when the target cell has poor horizontal alignment and simulation shows positive gain in the option direction.
- `tilt_down`: high score when overshooting/overlap or vertical geometry indicates the beam should be pressed down and simulation supports gain.
- `tilt_up`: high score when the user is below/outside vertical mainlobe and simulation supports lifting.
- `increase_power`: high score when target-cell coverage is weak and interference/overlap risk is acceptable.
- `decrease_power`: high score when over-coverage, overlap, or interference indicates the cell is too strong.
- `decrease_cov_threshold`: high score when inter-frequency A2/A5 thresholds likely block measurements or handover toward a better cell.
- `increase_a3_offset`: high score when handover is too aggressive or ping-pong risk exists.
- `decrease_a3_offset`: high score when serving cell stickiness prevents handover to a stronger neighbor.
- `modify_pdcch_symbols`: high score when CCE fail rate/utilization/allocation success points to control-channel pressure.
- `check_server_transmission`: high score when radio metrics look healthy but throughput is poor.
- `insufficient_data`: high score only when key data is missing, contradictory, or API failures prevent evidence gathering.

The scorer should produce stable rankings even without a model call.

### QwenAdjudicator

Single-model reviewer, not a free-form agent.

Inputs:

- Task type and options.
- Top option scores, normally top 6-8.
- Compact evidence summary.
- Required answer count range.

Output strict JSON:

```json
{
  "selected": ["C3", "C7"],
  "reasoning_summary": "Short evidence-grounded explanation.",
  "confidence": 0.82,
  "drop": [{"id": "C4", "why": "radio evidence is not healthy"}]
}
```

Rules:

- Use only `Qwen3.5-35B-A3B`.
- Temperature should be low, around `0.0` to `0.1`.
- If JSON parsing fails, call the same model once for repair or fall back to deterministic top scores.
- Do not expose ground-truth `answer`.
- Do not ask the model to call raw server tools.

### AnswerFormatter

Final deterministic output layer.

Responsibilities:

- Remove `\boxed{}` if present.
- Keep only valid option IDs from the task options.
- Deduplicate.
- Sort by numeric suffix for multi-answer outputs.
- Enforce answer count:
  - single: exactly 1.
  - multi: keep highest-confidence IDs within expected range.
- Return fallback:
  - if no candidate survives, use highest deterministic scorer candidate.
  - if evidence is unavailable, select the `insufficient_data` option if present.

### TraceWriter

Writes scenario trace files for debugging and Phase 2/3 run audit.

Suggested files:

```text
results_track1/
  result.csv
  results.json
  traces/
    <scenario_id>.json
```

Trace contents:

- Scenario ID.
- Tag and option list.
- Data source mode: local or API.
- API calls made.
- Extracted features.
- Option scores.
- Qwen adjudication prompt hash or prompt preview.
- Qwen response.
- Final normalized answer.
- Latency.

## Track 1 Solving Flow

```text
solve_scenario(scenario)
  -> normalize Track1Task
  -> load telemetry through Track1DataProvider
  -> parse raw tables into dataframes
  -> extract wireless features
  -> parse all options
  -> score all options
  -> choose preliminary answer set
  -> optionally ask Qwen to adjudicate top candidates
  -> normalize final answer
  -> write trace
  -> return {scenario_id, answer}
```

## Data Provider Details

Detection for local vs API:

```python
def has_real_local_data(scenario):
    fields = ["user_plane_data", "network_configuration_data", "traffic_data", "mr_data"]
    return any(
        isinstance(scenario["data"].get(field), str)
        and "|" in scenario["data"][field]
        and "Please use the API" not in scenario["data"][field]
        for field in fields
    )
```

Local parsing:

```python
pd.read_csv(io.StringIO(raw), sep="|")
```

API retrieval:

- `GET /user-plane-data`
- `GET /config-data`
- `GET /get_kpi_data`
- `GET /get_mr_data`
- `GET /throughput-logs`

Headers:

```python
{
    "Content-Type": "application/json",
    "Authorization": f"Bearer {token}",
    "X-Scenario-Id": scenario_id,
    "X-API-Token": token
}
```

The sample code hardcodes placeholder tokens; the new architecture must load tokens from environment variables or CLI.

## Model Usage Policy

Use the model sparingly.

Default:

- Deterministic feature extraction and option scoring always run.
- Qwen adjudication runs once when enabled.
- Qwen repair runs at most once if the adjudication output is malformed.

No iterative tool-calling loop is required for Track 1.

Recommended limits:

- `MAX_MODEL_CALLS_PER_SCENARIO = 2`
- `MAX_API_CALLS_PER_SCENARIO = 30`
- `MAX_TOP_OPTIONS_FOR_MODEL = 8`
- `MODEL_TEMPERATURE = 0.1`
- `MODEL_MAX_TOKENS = 1200`

## Main.py Implementation Plan

Implement these pieces in `Wireless_Troubleshooting/main.py` in this order:

1. Keep `Environment`, but remove hardcoded tokens and add response caching.
2. Add `Track1DatasetLoader` for local JSON input.
3. Add `Track1DataProvider` with local/API auto mode.
4. Add table parsing helpers for pipe-delimited strings.
5. Add `WirelessFeatureExtractor`.
6. Add `OptionParser`.
7. Add `OptionScorer`.
8. Add `QwenAdjudicator`.
9. Add `AnswerFormatter`.
10. Replace `AgentsRunner.run()` with `Track1Agent.solve_scenario()`.
11. Replace `benchmark()` with a run loop that can read from local JSON or `/scenario/all`.
12. Write `result.csv` with columns `ID,Answer`.
13. Write `results.json` and per-scenario traces.

## CLI Contract

Recommended command:

```bash
python "Wireless_Troubleshooting/main.py" \
  --input_json "Wireless_Troubleshooting/data/Phase_2/test.json" \
  --server_url "https://124.71.227.61/no" \
  --model_url "$MODEL_BASE_URL" \
  --model_name "qwen/qwen3.5-35b-a3b" \
  --save_dir "./results_track1" \
  --use_local_data auto \
  --adjudicate
```

Output:

```text
results_track1/result.csv
results_track1/results.json
results_track1/traces/<scenario_id>.json
```

## Result CSV Format

For Track 1 standalone:

```csv
ID,Answer
102fb27a-f7a4-480b-ac9b-ef51d7feb912,C3
1cb15db5-674a-4586-9ff1-a739e00c98e8,C5|C7
```

If later integrated into the combined submission:

```csv
ID,Wireless_Troubleshooting,IP_Network_Troubleshooting
102fb27a-f7a4-480b-ac9b-ef51d7feb912,C3,
```

## Why This Is Better Than The Sample Agent

The sample `AgentsRunner` lets the model choose server tools and reasons over raw tool outputs. That is flexible but wasteful and unstable.

Track 1 has a fixed wireless optimization problem shape. A deterministic pipeline can:

- Always collect the right telemetry.
- Avoid missing critical tables.
- Avoid repeated model/tool loops.
- Score every option consistently.
- Use Qwen as a focused judge instead of a full controller.
- Produce valid option IDs every time.

## Acceptance Criteria

- `Wireless_Troubleshooting/main.py` can solve Phase 1 local-data scenarios without running the server.
- `Wireless_Troubleshooting/main.py` can solve Phase 2 API-backed scenarios through `server_url`.
- No ground-truth `answer` field is used during solving.
- Single-answer outputs contain exactly one valid option ID.
- Multi-answer outputs are valid IDs sorted by numeric suffix and joined with `|`.
- Traces contain data mode, evidence summary, option scores, model adjudication, and final answer.
- Only one model runtime is configured: `Qwen3.5-35B-A3B`.
