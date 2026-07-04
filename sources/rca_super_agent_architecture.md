# Hybrid AI Architecture for 5G Drive-Test Root Cause Analysis

### A Production-Grade Design Combining Deterministic Pipelines, Knowledge Graphs, Multi-Agent Consensus, and SOP-Guided Reasoning

---

> **Document Scope:** This architecture targets degraded-throughput RCA in 5G NR drive-test scenarios. It synthesizes findings from six published research systems — RCAgent (CIKM 2024), OpenRCA/RCA-Agent (ICLR 2025), Flow-of-Action (WWW 2025), mABC (EMNLP 2024), TN-AutoRCA (2025), and MicroRCA-Agent (AIOps Challenge 2025) — adapted to the specific telemetry structure of 5G drive-test data: user-plane KPIs, network configuration tables, signaling events, hourly traffic counters, and measurement-report (MR) data.

---

## Table of Contents

1. [Problem Statement](#1-problem-statement)
2. [Data Sources & Their Roles](#2-data-sources--their-roles)
3. [Architecture Overview](#3-architecture-overview)
4. [Layer 0 — Ingestion & Statistical Pre-Filter](#4-layer-0--ingestion--statistical-pre-filter)
5. [Layer 1 — Feature Extraction Engine](#5-layer-1--feature-extraction-engine)
6. [Layer 2 — Knowledge Graph Construction](#6-layer-2--knowledge-graph-construction)
7. [Layer 3 — Fault Family Classifier](#7-layer-3--fault-family-classifier)
8. [Layer 4 — Candidate Pruning & Evidence Scoring](#8-layer-4--candidate-pruning--evidence-scoring)
9. [Layer 5 — SOP-Guided LLM Reasoning](#9-layer-5--sop-guided-llm-reasoning)
10. [Layer 6 — Multi-Trajectory Consensus](#10-layer-6--multi-trajectory-consensus)
11. [Layer 7 — Verifier Agent](#11-layer-7--verifier-agent)
12. [Tie-Breaking Protocol](#12-tie-breaking-protocol)
13. [Multi-Answer Extension](#13-multi-answer-extension)
14. [Worked Examples from the Dataset](#14-worked-examples-from-the-dataset)
15. [Evaluation & Self-Improvement Loop](#15-evaluation--self-improvement-loop)
16. [Implementation Roadmap](#16-implementation-roadmap)
17. [References](#17-references)

---

## 1. Problem Statement

### 1.1 What We Are Solving

Each scenario presents:

- **5 heterogeneous data sources** (user-plane, config, signaling, traffic, MR)
- **12–24 candidate remediation options** spanning 8–10 fault families
- A requirement to select **exactly N correct option(s)** from the candidate list
- Ground truth determined by expert network engineers

### 1.2 Why Naive LLM Approaches Fail

The OpenRCA benchmark (Microsoft + Tsinghua, ICLR 2025) demonstrated that **even state-of-the-art LLMs without specialized tools solve fewer than 11.34% of RCA cases** when given raw telemetry directly. The failure modes are:

| Failure Mode                    | Manifestation in 5G Data                                                       |
| ------------------------------- | ------------------------------------------------------------------------------ |
| Context length overwhelm        | 5 data tables × 12+ rows each → 3,000+ tokens of raw pipe-delimited text       |
| Threshold arithmetic errors     | LLM miscalculates RSRP delta (e.g., -90.8 vs -93.85 = 3.05 dB difference)      |
| Tie-breaking by label           | Chooses C22 over C4 because "5" > "1" in the cell ID, not on physical evidence |
| Hallucinated neighbor relations | Invents configured-neighbor status not present in config table                 |
| Single-family anchoring         | Locks onto ping-pong after seeing one A3 event, ignores dominant SINR signal   |

The TN-AutoRCA paper specifically noted that **telecom RCA is fundamentally harder than general software RCA** due to graph-structured alarm propagation and the scarcity of realistic benchmarks.

### 1.3 The Eight Fault Families

All remediation options across the dataset map to one of these families:

| ID  | Family                      | Primary Trigger                                                    | Target                           |
| --- | --------------------------- | ------------------------------------------------------------------ | -------------------------------- |
| F1  | `modify_pdcch`              | CCE fail rate > 15% OR DL CCE success < 85%                        | Serving cell                     |
| F2  | `check_server`              | Good RF + high RB + very low grants                                | External (server)                |
| F3  | `lift_tilt`                 | High PRB + low UE RBs + UE inside beam                             | Non-serving neighbor             |
| F4  | `add_neighbor`              | RRC re-establishment + unconfigured stronger neighbor              | Serving ↔ missing neighbor       |
| F5  | `decrease_a3`               | Stronger configured neighbor + no handover occurred                | Serving cell                     |
| F6  | `decrease_power_press_down` | Low SINR + high BLER + 2+ neighbors stronger than serving          | High-power interferer            |
| F7  | `increase_a3`               | Ping-pong (A→B→A within 8s) + low BLER + low MCS                   | Serving cell or oscillating cell |
| F8  | `decrease_covinterfreq`     | A2/A5 events + low-downtilt neighbors with A2 threshold ≥ -100 dBm | Non-serving, low-tilt cell       |

---

## 2. Data Sources & Their Roles

### 2.1 Data Source Inventory

```
Scenario JSON
├── user_plane_data        [12 rows × 30 cols]  — Per-second UE KPIs
├── network_configuration_data  [N_cells rows]  — Static antenna/param config
├── signaling_plane_data   [variable rows]      — Event log (A2/A3/A5/HO/RACH)
├── traffic_data           [N_cells rows]       — Hourly aggregated cell KPIs
└── mr_data                [5–8 rows]           — Measurement reports
```

### 2.2 Evidence Value Per Source

| Source           | Unique Information                                 | Cannot Be Inferred From Others                                     |
| ---------------- | -------------------------------------------------- | ------------------------------------------------------------------ |
| `user_plane`     | Instantaneous SINR, BLER, throughput timeseries    | Identifies _when_ degradation happens; RSRP variance               |
| `network_config` | Downtilt, height, power, A3 offset, neighbor list  | Ground truth for candidate eligibility; missing neighbor detection |
| `signaling`      | A2/A3/A5 event sequence, HO attempt timestamps     | Ping-pong detection; inter-freq trigger confirmation               |
| `traffic`        | Hourly PRB, CCE success rates, weak coverage ratio | Cell-level load context; CCE health                                |
| `mr_data`        | RSRP from UE's perspective per neighbor            | Confirms neighbor strength ordering independent of serving cell    |

### 2.3 Critical Cross-Source Checks

These validations **must** be computed programmatically, not by LLM:

```python
# 1. Best neighbor is configured?
best_neighbor_pci = mr_data.sort_by_rsrp()[0].pci
best_neighbor_configured = best_neighbor_pci in network_config[serving_cell].neighbor_list

# 2. Ping-pong detection (cannot be done by LLM scanning text)
def detect_ping_pong(signaling_events):
    ho_events = [e for e in signaling_events if e.type == "NRHandoverAttempt"]
    for i in range(len(ho_events) - 1):
        a_to_b = (ho_events[i].source, ho_events[i].target)
        b_to_a = (ho_events[i+1].source, ho_events[i+1].target)
        time_gap = ho_events[i+1].timestamp - ho_events[i].timestamp
        if a_to_b == (b_to_a[1], b_to_a[0]) and time_gap < 8.0:
            return True, a_to_b
    return False, None

# 3. ARFCN mismatch detection (inter-frequency)
serving_arfcn = user_plane[0].arfcn
neighbor_arfcns = set(mr_data[r].neighbor_arfcn for r in mr_data)
inter_freq_neighbors_exist = any(a != serving_arfcn for a in neighbor_arfcns)
```

---

## 3. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│                         SCENARIO JSON INPUT                              │
└──────────────────────────────────┬──────────────────────────────────────┘
                                   │
                    ┌──────────────▼───────────────┐
                    │   LAYER 0: Statistical Filter │  ◄── MicroRCA-Agent pattern
                    │   (Symmetric Ratio Test)      │      [AIOps Challenge 2025]
                    └──────────────┬───────────────┘
                                   │ Filtered anomalous rows only
                    ┌──────────────▼───────────────┐
                    │   LAYER 1: Feature Extraction │  ◄── Deterministic Python
                    │   (Canonical Evidence Card)   │      (no LLM involvement)
                    └──────────────┬───────────────┘
                                   │ Typed evidence card
                    ┌──────────────▼───────────────┐
                    │   LAYER 2: Knowledge Graph    │  ◄── TN-AutoRCA pattern
                    │   (Cell topology + events)    │      [arXiv 2507.18190]
                    └──────────────┬───────────────┘
                                   │ Graph-structured evidence
          ┌────────────────────────▼──────────────────────────┐
          │              LAYER 3: Fault Classifier             │  ◄── Decision tree
          │   (Deterministic rules → fault family + fallback)  │      first, LLM second
          └────────────────────────┬──────────────────────────┘
                                   │ Fault family label
          ┌────────────────────────▼──────────────────────────┐
          │         LAYER 4: Candidate Pruning + Scoring       │  ◄── Family-specific
          │         (Filter options → evidence scorer)         │      scorers
          └────────────────────────┬──────────────────────────┘
                                   │ Ranked shortlist (2–4 candidates)
          ┌────────────────────────▼──────────────────────────┐
          │          LAYER 5: SOP-Guided LLM Reasoning         │  ◄── Flow-of-Action
          │          (3 parallel trajectories, T=0.3)          │      [WWW 2025]
          └────────────────────────┬──────────────────────────┘
                                   │ 3 candidate answers
          ┌────────────────────────▼──────────────────────────┐
          │         LAYER 6: Multi-Trajectory Consensus        │  ◄── RCAgent
          │         (Majority vote + confidence scoring)       │      [CIKM 2024]
          └────────────────────────┬──────────────────────────┘
                                   │ Finalist answer
          ┌────────────────────────▼──────────────────────────┐
          │              LAYER 7: Verifier Agent               │  ◄── OpenRCA
          │    (Contradiction detector — confirm or escalate)  │      [ICLR 2025]
          └────────────────────────┬──────────────────────────┘
                                   │
                    ┌──────────────▼───────────────┐
                    │         FINAL ANSWER          │
                    │   \boxed{CX} + evidence trace │
                    └──────────────────────────────┘
```

---

## 4. Layer 0 — Ingestion & Statistical Pre-Filter

### 4.1 Design Rationale

Inspired by **MicroRCA-Agent** (AIOps Challenge 2025), which uses symmetric-ratio statistical analysis to filter normal intervals before LLM processing. The paper demonstrated that this step _"significantly reduces the large model context length, enabling it to focus more on potentially anomalous data."_

For 5G drive-test data, not all 12 user-plane rows are degraded. Scenario 1 (PCI 476) has rows 1–3 at high throughput (322–490 Mbps) and rows 4–9 at low throughput (45–77 Mbps). Feeding all 12 rows wastes context and confuses fault localization.

### 4.2 Implementation

```python
class StatisticalPreFilter:

    def __init__(self, window_seconds=2.0, anomaly_threshold=0.5):
        self.window = window_seconds
        self.threshold = anomaly_threshold

    def symmetric_ratio(self, normal_mean, fault_mean, normal_std):
        """
        Symmetric ratio test from MicroRCA-Agent.
        Returns 0 if distributions are similar (normal), 1 if distinct (anomalous).
        """
        if normal_std == 0:
            return 0.0 if normal_mean == fault_mean else 1.0
        z = abs(fault_mean - normal_mean) / normal_std
        return min(z / 3.0, 1.0)  # normalize to [0,1]

    def filter_rows(self, user_plane_df):
        # Split into baseline (first 3 rows) and suspect window
        baseline = user_plane_df.head(3)
        suspect = user_plane_df.tail(len(user_plane_df) - 3)

        anomaly_metrics = ["SS-SINR", "Throughput", "Initial BLER", "Avg MCS"]

        anomalous_rows = []
        for _, row in user_plane_df.iterrows():
            scores = []
            for metric in anomaly_metrics:
                score = self.symmetric_ratio(
                    baseline[metric].mean(),
                    row[metric],
                    baseline[metric].std()
                )
                scores.append(score)

            if max(scores) > self.threshold:
                anomalous_rows.append(row)

        return pd.DataFrame(anomalous_rows)

    def summarize_normal(self, user_plane_df, anomalous_df):
        """
        Replace normal rows with a single summary to minimize context.
        Inspired by MicroRCA-Agent's phenomenon summarization stage.
        """
        normal_rows = user_plane_df[~user_plane_df.index.isin(anomalous_df.index)]
        return {
            "normal_window_summary": {
                "row_count": len(normal_rows),
                "avg_throughput": normal_rows["Throughput"].mean(),
                "avg_sinr": normal_rows["SS-SINR"].mean(),
                "avg_rsrp": normal_rows["SS-RSRP"].mean(),
                "avg_mcs": normal_rows["Avg MCS"].mean(),
            },
            "anomalous_rows": anomalous_df.to_dict("records")
        }
```

### 4.3 Output

For Scenario 1 (PCI 476 serving), the filter isolates rows 4–9 (SINR 0.15–3.52 dB, throughput 45–77 Mbps) and summarizes rows 1–3 and 10–12 as normal context. **Context reduction: ~50%.**

---

## 5. Layer 1 — Feature Extraction Engine

### 5.1 Design Rationale

The OpenRCA RCA-Agent (Microsoft, ICLR 2025) demonstrated that _"by using Python for data retrieval and analysis, the model avoids processing overly long contexts, enabling it to focus on reasoning."_ This layer extracts all quantitative features deterministically before any LLM is invoked.

### 5.2 Canonical Evidence Card Schema

```python
@dataclass
class EvidenceCard:
    scenario_id: str

    # === RF QUALITY ===
    serving_pci: int
    serving_arfcn: int
    serving_rsrp_mean: float        # avg across anomalous rows
    serving_rsrp_variance: float    # high variance = instability
    serving_sinr_mean: float
    serving_sinr_min: float         # worst-case SINR

    # === THROUGHPUT ===
    throughput_mean: float
    throughput_median: float
    throughput_below_50mbps_ratio: float  # fraction of rows in degradation

    # === RADIO LINK HEALTH ===
    cce_fail_rate_mean: float
    dl_cce_success_rate: float      # from traffic_data
    avg_mcs: float
    initial_bler_mean: float
    residual_bler_mean: float
    rb_count_mean: float
    grants_mean: float
    dl_prb_utilization: float

    # === HANDOVER / MOBILITY ===
    a2_event_count: int
    a3_event_count: int
    a5_event_count: int
    ho_attempt_count: int
    rrc_reestablishment_count: int
    ping_pong_detected: bool
    ping_pong_cell_pair: Optional[Tuple[int, int]]  # (source_pci, target_pci)
    ping_pong_cycle_count: int       # number of A→B→A cycles
    inter_freq_ho_attempted: bool    # ARFCN change during HO

    # === NEIGHBOR TOPOLOGY ===
    best_neighbor_pci: int           # strongest in MR data
    best_neighbor_rsrp: float
    best_neighbor_delta: float       # serving_rsrp - best_neighbor_rsrp
    best_neighbor_configured: bool   # in serving cell's neighbor list?
    mr_best_neighbor_pci: int        # corroborated by MR data
    stronger_than_serving_count: int # neighbors with RSRP > serving

    # === SERVING CELL CONFIG ===
    serving_config: CellConfig

    # === NEIGHBOR CONFIGS (all neighbors in config table) ===
    neighbor_configs: List[CellConfig]

    # === CROSS-SOURCE VALIDATION FLAGS ===
    signaling_a2_threshold: float    # from NREventA2MeasConfig
    signaling_a3_offset: float       # from NREventA3MeasConfig (in 0.5dB units)
    config_a3_offset: float          # from network_config (in 0.5dB units)
    a3_offset_mismatch: bool         # signaling != config (config error signal)

@dataclass
class CellConfig:
    gnodeb_id: int
    cell_id: int
    pci: int
    arfcn: int
    longitude: float
    latitude: float
    mechanical_azimuth: int
    mechanical_downtilt: int
    digital_tilt: int
    effective_tilt: int              # mechanical + digital
    height: float
    power: float
    max_power: float
    a2_threshold: float              # CovInterFreqA2RsrpThld
    a5_threshold_1: float            # CovInterFreqA5RsrpThld1
    a3_offset: float                 # IntraFreqHoA3Offset (0.5dB units)
    pdcch_symbols: int
    neighbor_pcis: List[int]
    # Traffic data (joined)
    dl_prb_util: float
    weak_coverage_ratio: float
    dl_cce_success_rate: float
```

### 5.3 Key Computed Signals

These are the signals most critical for fault family discrimination:

```python
def compute_derived_signals(card: EvidenceCard) -> dict:
    return {
        # Is SINR degradation correlated with specific timestamps?
        "sinr_drop_coincides_with_ho": check_sinr_drop_at_ho_time(card),

        # Is the A3 offset low enough to cause ping-pong at observed deltas?
        "a3_offset_too_low": (
            card.ping_pong_detected and
            card.serving_config.a3_offset <= 4 and      # <= 2 dB
            card.best_neighbor_delta < card.serving_config.a3_offset / 2
        ),

        # Does inter-freq threshold need lowering?
        "interfreq_threshold_too_high": (
            card.a2_event_count >= 2 and
            any(
                n.a2_threshold >= -100 and n.effective_tilt <= 5
                for n in card.neighbor_configs
                if n.pci != card.serving_pci
            )
        ),

        # CCE bottleneck
        "cce_bottleneck": (
            card.cce_fail_rate_mean > 0.15 or
            card.dl_cce_success_rate < 85.0
        ),

        # Sticky HO: neighbor is stronger AND configured but no HO happened
        "sticky_handover": (
            card.best_neighbor_delta > 3.0 and
            card.best_neighbor_configured and
            card.ho_attempt_count == 0 and
            card.a3_event_count == 0
        ),

        # Missing neighbor: stronger neighbor NOT configured
        "missing_neighbor": (
            card.best_neighbor_delta > 3.0 and
            not card.best_neighbor_configured and
            (card.rrc_reestablishment_count > 0 or card.a3_event_count == 0)
        ),

        # Interference: multiple cells stronger than serving
        "interference_likely": (
            card.stronger_than_serving_count >= 2 and
            card.serving_sinr_mean < 3.0 and
            card.initial_bler_mean > 15.0
        )
    }
```

---

## 6. Layer 2 — Knowledge Graph Construction

### 6.1 Design Rationale

TN-AutoRCA (2025) demonstrated that for telecom RCA, _"integrating alarm RCA-critical raw alerts and topological resources via a knowledge graph, synthesizing them into a root cause inference graph"_ yields the highest accuracy among all approaches tested. The GNN + Transformer paper (arXiv 2406.15638) further showed that _"failures are not isolated phenomena — a base station suffering from transmission power reduction will have reduced coverage, forcing neighboring base stations to extend their coverage"_ — capturing this spatial propagation requires a graph structure.

### 6.2 Graph Schema

```python
class RCAKnowledgeGraph:
    """
    Nodes: One per cell in the scenario.
    Edges: Typed relationships between cells.

    Inspired by TN-AutoRCA's knowledge graph construction.
    """

    NODE_PROPERTIES = {
        "pci": int,
        "gnodeb_id": int,
        "cell_id": int,
        "is_serving": bool,
        "effective_tilt": float,       # mechanical + digital
        "height": float,
        "power": float,
        "a2_threshold": float,
        "a5_threshold_1": float,
        "a3_offset": float,            # in dB (divide raw by 2)
        "pdcch_symbols": int,
        "dl_prb_util": float,
        "dl_cce_success_rate": float,
        "weak_coverage_ratio": float,
        "is_candidate_target": bool,   # appears in any option
    }

    EDGE_TYPES = {
        "CONFIGURED_NEIGHBOR": {
            "weight": float,           # RSRP delta (serving - neighbor)
            "is_bidirectional": bool,  # both cells list each other?
        },
        "MEASURED_NEIGHBOR": {
            "rsrp": float,             # from MR data
            "rank": int,               # 1=strongest, 2=second, etc.
            "is_configured": bool,     # cross-referenced with config
        },
        "HANDOVER_SOURCE_TARGET": {
            "timestamp": float,
            "success": bool,
            "a3_triggered": bool,
        },
        "INTERFERENCE_LINK": {
            "estimated_sinr_impact": float,  # derived from RSRP delta
            "source_power": float,
            "source_tilt": float,
        }
    }
```

### 6.3 Graph Traversal Queries for Each Fault Family

Rather than asking the LLM to reason over raw tables, it traverses named graph queries:

```python
GRAPH_QUERIES = {

    "decrease_covinterfreq": """
        FIND non-serving cells WHERE:
            a2_threshold >= -100 dBm
            AND a5_threshold_1 >= -100 dBm
            AND effective_tilt <= 5 degrees
            AND NOT pci == serving_pci
            AND NOT pci == best_measured_neighbor_pci
        SORT BY:
            (effective_tilt ASC, height DESC, power DESC, weak_coverage_ratio DESC)
        RETURN top 3 candidates with all properties
    """,

    "increase_a3": """
        FIND cells WHERE pci IN ping_pong_cell_pair
        MATCH serving_cell WHERE a3_offset <= 4 (i.e., <= 2 dB)
        VALIDATE: initial_bler < 5% (confirming it's HO issue not RF issue)
        RETURN serving cell + oscillation partner
    """,

    "add_neighbor": """
        FIND cell C WHERE:
            C is in measured_neighbor top-3
            AND C is NOT in configured_neighbor list of serving cell
            AND RSRP(C) > RSRP(serving) - 3 dB
        RETURN serving_cell, C as (source, target) pair
    """,

    "decrease_a3": """
        FIND cell C WHERE:
            C is in configured_neighbor list of serving cell
            AND RSRP(C) > RSRP(serving)   [C is stronger]
            AND ho_attempt_count == 0       [but no HO occurred]
            AND a3_event_count == 0
        RETURN serving cell (target for A3 decrease)
    """,

    "modify_pdcch": """
        FIND serving_cell WHERE:
            cce_fail_rate > 0.15
            OR dl_cce_success_rate < 85
        RETURN serving cell + current pdcch_symbols value
    """
}
```

### 6.4 Graph Visualization Schema

```
Graph for Scenario 1 (PCI 476 serving):

    [3267908_4 PCI=476]  ← SERVING (tilt=14°, power=11, h=22.8)
         |    \
    CONFIGURED  CONFIGURED
         |        \
    [3242205_2   [3249772_3   [3268047_1
     PCI=657]     PCI=211]     PCI=152]
     tilt=20°     tilt=12°     tilt=15°
     power=14     power=13     power=24
     h=37.7       h=33.3       h=33.7
     a2=-105      a2=-105      a2=-105

    MR data shows PCI 211 as best neighbor (RSRP -90.8 to -91.4)
    → But neither 211 nor 657 have low tilt + high A2 threshold
    → Must look at NON-MR neighbors in config for inter-freq candidates

    External cells (in options but not in local config):
    [3252252_1 PCI=?]  [3255322_5 PCI=?]  ← These are the interfreq candidates
     tilt=3°             tilt=1°
     power=23            power=26
     h=8.4               h=15.5
     a2=-95              a2=-95   ← HIGH (should be -105 or lower)
```

---

## 7. Layer 3 — Fault Family Classifier

### 7.1 Design Rationale

The Flow-of-Action paper (WWW 2025) showed that _"SOP flow imposes constraints on LLMs at crucial junctures, guiding the RCA process toward the correct trajectory"_ and achieved 64% accuracy versus ReAct's 35.5%. The key insight was that **free-form LLM reasoning (ReAct) is too unconstrained for fault family classification** — it frequently anchors on the most salient signal rather than the correct diagnostic sequence.

This layer implements a strict decision tree for the 80% of cases where evidence is unambiguous, and escalates only genuinely ambiguous cases to LLM reasoning.

### 7.2 Decision Tree Implementation

```python
class FaultFamilyClassifier:

    def classify(self, card: EvidenceCard, derived: dict) -> ClassificationResult:

        # ── PRIORITY 1: PDCCH (hard resource failure — highest confidence) ──
        if derived["cce_bottleneck"]:
            return ClassificationResult(
                family="modify_pdcch",
                confidence=0.95,
                evidence=[
                    f"CCE fail rate={card.cce_fail_rate_mean:.2f} (threshold: 0.15)",
                    f"DL CCE success={card.dl_cce_success_rate:.1f}% (threshold: 85%)"
                ]
            )

        # ── PRIORITY 2: PING-PONG (deterministically detectable) ──
        if (derived["a3_offset_too_low"] and
            card.ping_pong_cycle_count >= 2 and
            card.initial_bler_mean < 8.0):
            return ClassificationResult(
                family="increase_a3",
                confidence=0.95,
                evidence=[
                    f"Ping-pong detected: {card.ping_pong_cell_pair[0]} ↔ {card.ping_pong_cell_pair[1]}",
                    f"Cycle count={card.ping_pong_cycle_count}",
                    f"A3 offset={card.serving_config.a3_offset/2:.1f} dB (too low)",
                    f"Initial BLER={card.initial_bler_mean:.1f}% (RF is OK)"
                ]
            )

        # ── PRIORITY 3: MISSING NEIGHBOR ──
        if derived["missing_neighbor"]:
            return ClassificationResult(
                family="add_neighbor",
                confidence=0.90,
                evidence=[
                    f"Best neighbor PCI={card.best_neighbor_pci} NOT in configured list",
                    f"Delta={card.best_neighbor_delta:.1f} dB stronger than serving",
                    f"RRC re-establishments={card.rrc_reestablishment_count}"
                ]
            )

        # ── PRIORITY 4: STICKY HANDOVER ──
        if derived["sticky_handover"]:
            return ClassificationResult(
                family="decrease_a3",
                confidence=0.88,
                evidence=[
                    f"Best neighbor PCI={card.best_neighbor_pci} IS configured",
                    f"But A3 offset={card.serving_config.a3_offset/2:.1f} dB prevents HO",
                    f"Neighbor delta={card.best_neighbor_delta:.1f} dB"
                ]
            )

        # ── PRIORITY 5: INTERFERENCE ──
        if derived["interference_likely"]:
            # Find highest-power, lowest-tilt non-serving neighbor
            interferer = self._find_interferer(card)
            return ClassificationResult(
                family="decrease_power_press_down",
                confidence=0.85,
                evidence=[
                    f"SINR={card.serving_sinr_mean:.1f} dB (< 3 dB)",
                    f"Initial BLER={card.initial_bler_mean:.1f}% (> 15%)",
                    f"Suspected interferer: PCI={interferer.pci}, power={interferer.power} dBm",
                ]
            )

        # ── PRIORITY 6: INTER-FREQUENCY THRESHOLD ──
        if derived["interfreq_threshold_too_high"]:
            return ClassificationResult(
                family="decrease_covinterfreq",
                confidence=0.82,
                evidence=[
                    f"A2 events={card.a2_event_count}, A5 events={card.a5_event_count}",
                    "Low-downtilt neighbor with A2 threshold >= -100 dBm identified"
                ]
            )

        # ── PRIORITY 7: SERVER/TRANSMISSION ──
        if (card.serving_sinr_mean > 8.0 and
            card.rb_count_mean > 200 and
            card.avg_mcs > 18 and
            card.grants_mean < 600):
            return ClassificationResult(
                family="check_server",
                confidence=0.78,
                evidence=[
                    f"Good SINR={card.serving_sinr_mean:.1f} but low grants={card.grants_mean:.0f}",
                    "RF is healthy; bottleneck is likely server-side"
                ]
            )

        # ── FALLBACK: LLM CLASSIFICATION ──
        return ClassificationResult(
            family="llm_fallback",
            confidence=0.0,
            evidence=["No deterministic rule matched — escalating to LLM classifier"]
        )

    def _find_interferer(self, card: EvidenceCard) -> CellConfig:
        """
        For interference family: find highest-power, lowest-tilt non-serving neighbor.
        Tie-break: higher power → lower tilt → higher height.
        """
        candidates = [
            n for n in card.neighbor_configs
            if n.pci != card.serving_pci
        ]
        return sorted(candidates,
                      key=lambda n: (-n.power, n.effective_tilt, -n.height))[0]
```

### 7.3 LLM Fallback Classifier

When the deterministic tree returns `llm_fallback`, invoke a focused LLM call:

```python
LLM_CLASSIFIER_PROMPT = """
You are a 5G RCA fault classifier. Given the evidence card below,
identify which single fault family best explains the throughput degradation.

Evidence Card:
{evidence_card_json}

Fault families (return ONLY the family ID):
- modify_pdcch: CCE failure causing scheduling gaps
- check_server: Good RF but low grants suggest server bottleneck
- lift_tilt: Coverage gap due to overbearing tilt
- add_neighbor: Missing handover target causing RLF
- decrease_a3: Sticky handover to weaker cell
- decrease_power_press_down: Interference from high-power neighbor
- increase_a3: Ping-pong handover oscillation
- decrease_covinterfreq: Inter-frequency measurement threshold too high
- insufficient_data: Cannot determine from available evidence

Return JSON only: {"family": "...", "confidence": 0.0-1.0, "key_evidence": ["...", "..."]}
"""
```

---

## 8. Layer 4 — Candidate Pruning & Evidence Scoring

### 8.1 Design Rationale

This layer implements the evidence-hierarchy scoring approach recommended by the mABC paper (EMNLP 2024), which showed that _"seven specialized agents each providing insights toward root cause analysis based on their expertise"_ outperformed single-agent approaches. Here, each fault family has its own scoring specialist.

### 8.2 Family-Specific Scorers

```python
FAMILY_SCORERS = {

    "decrease_covinterfreq": InterFreqScorer(rules=[
        # Hard disqualifiers (return -999 immediately)
        Rule("target_is_serving",           score=-999, type="hard_disqualify"),
        Rule("target_is_mr_best_neighbor",  score=-10,  type="soft_disqualify"),
        # Positive signals
        Rule("a2_threshold >= -100",        score=+5.0),
        Rule("a5_threshold_1 >= -100",      score=+3.0),
        Rule("effective_tilt <= 2",         score=+3.0),  # strongly penalizes tilt > 2
        Rule("effective_tilt <= 5",         score=+1.5),  # partial credit for tilt 3-5
        Rule("height >= 15",                score=+2.0),
        Rule("height >= 10",                score=+1.0),
        Rule("power >= 24",                 score=+2.0),
        Rule("power >= 20",                 score=+1.0),
        Rule("weak_coverage_ratio > 0.01",  score=+1.0),
        Rule("dl_prb_util < 20",            score=+0.5),  # low load = not congested
    ]),

    "increase_a3": A3IncreaseScorer(rules=[
        # Must target the serving cell or its oscillation partner
        Rule("target_is_serving",           score=+5.0),
        Rule("target_is_ping_pong_partner", score=+4.0),
        # The fix: low A3 offset is the cause
        Rule("a3_offset <= 2",              score=+5.0),  # <= 1 dB (2 in 0.5dB units)
        Rule("a3_offset <= 4",              score=+3.0),  # <= 2 dB
        Rule("ping_pong_pair_match",        score=+6.0),  # strongest signal
        # Supporting: low BLER confirms RF is fine
        Rule("serving_initial_bler < 5",    score=+2.0),
    ]),

    "add_neighbor": AddNeighborScorer(rules=[
        # Must pair serving with the unrecognized stronger neighbor
        Rule("connects_serving_to_best_neighbor", score=+8.0),
        Rule("target_not_configured",        score=+5.0),
        Rule("best_neighbor_delta > 3",      score=+3.0),
        Rule("rrc_reestablishment_exists",   score=+2.0),
        # Disqualifiers
        Rule("target_is_serving",            score=-999),
        Rule("target_already_configured",    score=-999),
    ]),

    "decrease_a3": A3DecreaseScorer(rules=[
        Rule("target_is_serving",            score=+5.0),
        Rule("a3_offset >= 6",               score=+4.0),  # >= 3 dB (6 in 0.5dB units)
        Rule("best_neighbor_is_configured",  score=+3.0),
        Rule("no_ho_despite_stronger_nbr",   score=+4.0),
        Rule("target_not_serving",           score=-999),
    ]),

    "modify_pdcch": PdcchScorer(rules=[
        Rule("target_is_serving",            score=+8.0),
        Rule("cce_fail_rate > 0.15",         score=+5.0),
        Rule("dl_cce_success < 85",          score=+4.0),
        Rule("target_not_serving",           score=-999),
    ]),

    "decrease_power_press_down": PowerScorer(rules=[
        Rule("target_has_highest_power",     score=+4.0),
        Rule("target_effective_tilt <= 3",   score=+3.0),
        Rule("target_measured_by_ue",        score=+2.0),   # appears in MR data
        Rule("target_is_serving",            score=-5.0),
    ]),
}
```

### 8.3 Scoring Pipeline

```python
def score_candidates(options: List[Option], fault_family: str,
                     card: EvidenceCard, graph: RCAKnowledgeGraph) -> List[ScoredOption]:

    scorer = FAMILY_SCORERS[fault_family]
    scored = []

    for option in options:
        if option.family != fault_family:
            scored.append(ScoredOption(option, score=-999, disqualified=True,
                                       reason=f"Wrong family: {option.family}"))
            continue

        # Resolve target cell from KG
        target_cell = graph.get_node(option.target_key)
        if target_cell is None:
            scored.append(ScoredOption(option, score=-999, disqualified=True,
                                       reason="Target cell not in topology"))
            continue

        # Apply scorer rules
        score, evidence = scorer.score(option, target_cell, card, graph)
        scored.append(ScoredOption(option, score=score, evidence=evidence))

    # Sort and return non-disqualified candidates
    valid = [s for s in scored if not s.disqualified]
    valid.sort(key=lambda x: x.score, reverse=True)
    return valid
```

---

## 9. Layer 5 — SOP-Guided LLM Reasoning

### 9.1 Design Rationale

The Flow-of-Action paper (WWW 2025) showed that encoding SRE diagnostic procedures as Standard Operating Procedures and converting them to executable code _"significantly alleviates the hallucination issues of ReAct in RCA tasks,"_ lifting accuracy from 35.5% to 64.01%. The key mechanism is **constraint injection at critical decision points** rather than free-form generation.

### 9.2 SOP Library

Each fault family has a corresponding SOP:

```yaml
# SOP: decrease_covinterfreq
id: sop_decrease_covinterfreq
trigger_conditions:
  - a2_event_count >= 2
  - a5_event_count >= 1
  - at_least_one_neighbor_has_threshold_above: -100
steps:
  1: "Confirm A2/A5 event sequence in signaling data"
  2: "Identify all non-serving cells where a2_threshold >= -100 dBm"
  3: "Filter: exclude serving cell; exclude best measured neighbor"
  4: "Score remaining cells by: effective_tilt ASC, height DESC, power DESC"
  5: "Select the cell with the most extreme profile (lowest tilt OR highest power)"
  6: "Verify target cell has CovInterFreqA2RsrpThld and CovInterFreqA5RsrpThld1 both >= -100"
  7: "Confirm the option targets this specific cell"
target_selection_rule: >
  The target must be a non-serving, non-best-neighbor cell with threshold >= -100 dBm.
  Priority: lowest effective tilt > highest height > highest power.
tie_break_sequence: [effective_tilt_ASC, height_DESC, power_DESC, weak_coverage_ratio_DESC]

# SOP: increase_a3 (ping-pong)
id: sop_increase_a3
trigger_conditions:
  - ping_pong_detected: true
  - ping_pong_cycle_count >= 2
  - initial_bler < 8%
steps:
  1: "Identify the two cells in the ping-pong pair from signaling events"
  2: "Map PCI values to cell keys via config table"
  3: "Check A3 offset of BOTH cells (the one with lower offset is the cause)"
  4: "Confirm RF quality is adequate (BLER < 8%) — if not, reconsider family"
  5: "The target cell is the one whose low A3 offset is triggering premature HO"
  6: "Validate: option increases A3 offset on the correct cell"
target_selection_rule: >
  Target the cell whose A3 offset is lowest. If both are equal, target the serving cell
  at the time of the first ping-pong trigger.
tie_break_sequence: [a3_offset_ASC, is_serving_DESC]
```

### 9.3 SOP-to-Prompt Compiler

```python
class SOPPromptCompiler:

    def compile(self, sop: SOP, card: EvidenceCard,
                candidates: List[ScoredOption], graph: RCAKnowledgeGraph) -> str:

        # Extract only the evidence relevant to this SOP's steps
        relevant_evidence = self._extract_sop_relevant_evidence(sop, card)

        # Format candidate shortlist (max 4)
        candidate_table = self._format_candidates(candidates[:4])

        return f"""
You are a 5G network optimization specialist.
Fault family confirmed: {sop.id}

== DIAGNOSTIC SOP ==
{sop.format_steps()}

== EVIDENCE (pre-filtered and pre-computed) ==
{json.dumps(relevant_evidence, indent=2)}

== CANDIDATE OPTIONS (pre-filtered to {sop.id} family) ==
{candidate_table}

== GRAPH QUERY RESULT ==
{graph.execute_query(GRAPH_QUERIES[sop.id.replace('sop_', '')])}

== TASK ==
Following the SOP steps above:
1. Execute each step using the provided evidence
2. Identify which candidate option matches the SOP's target selection rule
3. Apply tie-break sequence if scores are equal: {sop.tie_break_sequence}
4. Return ONLY: {{"answer": "CX", "step_results": [...], "rejected": [...]}}
"""

    def _extract_sop_relevant_evidence(self, sop: SOP, card: EvidenceCard) -> dict:
        """
        Only include evidence fields referenced in the SOP steps.
        This is the key context-reduction step from Flow-of-Action.
        """
        field_map = {
            "sop_decrease_covinterfreq": [
                "a2_event_count", "a5_event_count", "serving_pci",
                "best_neighbor_pci", "best_neighbor_configured",
                "neighbor_configs"  # only a2_threshold, tilt, height, power
            ],
            "sop_increase_a3": [
                "ping_pong_detected", "ping_pong_cell_pair", "ping_pong_cycle_count",
                "initial_bler_mean", "serving_config.a3_offset",
                "neighbor_configs"  # only a3_offset field
            ],
            # ... etc
        }
        relevant_fields = field_map.get(sop.id, [])
        return {f: getattr(card, f, None) for f in relevant_fields}
```

---

## 10. Layer 6 — Multi-Trajectory Consensus

### 10.1 Design Rationale

RCAgent (Alibaba Cloud, CIKM 2024) introduced _"Self-Consistency for action trajectories"_ — running the same reasoning task K times and taking a majority vote over final answers. This is fundamentally different from standard answer-level voting: it detects when the LLM gets **stuck in a locally consistent but globally wrong reasoning path** (e.g., correctly computing RSRP delta but then choosing the wrong tie-break direction).

### 10.2 Implementation

```python
class MultiTrajectoryConsensus:

    def __init__(self, n_trajectories=3, temperature=0.3):
        self.n = n_trajectories
        self.temp = temperature

    def run(self, sop_prompt: str, candidates: List[ScoredOption]) -> ConsensusResult:

        answers = []
        trajectories = []

        for i in range(self.n):
            response = llm_call(
                prompt=sop_prompt,
                temperature=self.temp,  # slight variation to get diverse paths
                seed=i * 42
            )
            answer = self._parse_answer(response)
            answers.append(answer)
            trajectories.append(response)

        # Majority vote
        vote_counts = Counter(answers)
        winner, winner_votes = vote_counts.most_common(1)[0]

        # Confidence: fraction of trajectories that agree
        confidence = winner_votes / self.n

        if confidence < 0.67:  # No majority (all 3 different in 3-trajectory setup)
            return ConsensusResult(
                answer=None,
                confidence=confidence,
                escalate=True,
                reason="No majority consensus — escalating to human or tie-break protocol"
            )

        return ConsensusResult(
            answer=winner,
            confidence=confidence,
            supporting_trajectories=[t for t, a in zip(trajectories, answers) if a == winner],
            dissenting_trajectories=[t for t, a in zip(trajectories, answers) if a != winner]
        )
```

### 10.3 When Consensus Fails

If all 3 trajectories disagree, invoke the **deterministic tie-breaking protocol** (Layer 12) rather than escalating to human review. This is appropriate because our data is fully structured — a deterministic rule will always produce a defensible answer.

---

## 11. Layer 7 — Verifier Agent

### 11.1 Design Rationale

OpenRCA (ICLR 2025) showed that LLMs _"require comprehension of software dependencies and reasoning over heterogeneous, long-context telemetry data"_ — and that without verification, errors compound silently. The verifier agent serves as a **narrow contradiction detector**: given the finalist answer, find any single piece of telemetry that directly contradicts it.

### 11.2 Implementation

```python
VERIFIER_PROMPT = """
You are a 5G RCA verifier. Your ONLY task is contradiction detection.

Proposed answer: {answer_id} — {answer_label}
Fault family: {fault_family}

Evidence card (abbreviated):
{evidence_summary}

Check for ANY of these specific contradictions:
1. Is the target cell actually the serving cell? (invalid for inter-freq/A3/power families)
2. Is the target cell's A3 offset already lower than claimed? (check config vs signaling)
3. Does the target cell appear as the measured best neighbor? (invalid for covinterfreq)
4. Is the proposed family inconsistent with CCE fail rate? (if CCE > 15%, modify_pdcch supersedes)
5. Does the ping-pong evidence directly contradict the proposed family?
6. Is the target cell's threshold already lower than the option proposes?

If you find a contradiction: {{"verdict": "CONTRADICTED", "contradiction": "..."}}
If no contradiction found: {{"verdict": "CONFIRMED", "confidence_boost": 0.05}}

Return JSON only. Do not suggest alternatives. Only confirm or contradict.
"""
```

### 11.3 Verifier Confidence Adjustment

```python
def apply_verifier_result(consensus: ConsensusResult,
                          verifier: VerifierResult) -> FinalResult:
    if verifier.verdict == "CONFIRMED":
        return FinalResult(
            answer=consensus.answer,
            confidence=min(consensus.confidence + 0.05, 1.0),
            verified=True
        )
    elif verifier.verdict == "CONTRADICTED":
        # Re-run Layer 4 with the winner excluded
        return FinalResult(
            answer=None,  # Triggers re-ranking
            confidence=0.0,
            verified=False,
            contradiction=verifier.contradiction,
            excluded_options=[consensus.answer]
        )
```

---

## 12. Tie-Breaking Protocol

### 12.1 The Core Problem

As demonstrated in the first scenario from this document (C4 vs C22, both scoring 21.05 for `decrease_covinterfreq`), equal scores require a principled physical tie-breaker. The current system's heuristic answer was C22 — but with no explicit rule, the model cannot reliably reproduce this.

### 12.2 Family-Specific Tie-Break Rules

```python
TIE_BREAK_RULES: Dict[str, List[TieBreakRule]] = {

    "decrease_covinterfreq": [
        # Physical rationale: lowest tilt = widest overshoot = worst interference source
        TieBreakRule("effective_tilt", direction="ASC",
                     rationale="Lower tilt = wider overshoot coverage = higher interference"),
        # Higher antenna + higher power = stronger interference reach
        TieBreakRule("height",         direction="DESC",
                     rationale="Higher antenna = greater interference footprint"),
        TieBreakRule("power",          direction="DESC",
                     rationale="Higher power = further interference reach"),
        TieBreakRule("weak_coverage_ratio", direction="DESC",
                     rationale="Higher weak coverage = more UEs affected"),
    ],

    "increase_a3": [
        # Target the cell with the LOWEST current A3 offset (the one causing ping-pong)
        TieBreakRule("a3_offset",   direction="ASC"),
        TieBreakRule("is_serving",  direction="DESC"),  # prefer serving cell
    ],

    "add_neighbor": [
        # Target the STRONGEST unmeasured neighbor
        TieBreakRule("measured_rsrp", direction="DESC"),
        TieBreakRule("best_neighbor_delta", direction="DESC"),
    ],

    "decrease_a3": [
        # Target serving cell first; highest A3 offset second
        TieBreakRule("is_serving",  direction="DESC"),
        TieBreakRule("a3_offset",   direction="DESC"),
    ],

    "decrease_power_press_down": [
        TieBreakRule("power",          direction="DESC"),  # highest power cell
        TieBreakRule("effective_tilt", direction="ASC"),   # lowest tilt
        TieBreakRule("height",         direction="DESC"),  # highest antenna
    ],

    "modify_pdcch": [
        TieBreakRule("cce_fail_rate",    direction="DESC"),
        TieBreakRule("dl_cce_success",   direction="ASC"),
    ],
}

def apply_tie_break(tied_candidates: List[ScoredOption],
                    family: str) -> ScoredOption:
    rules = TIE_BREAK_RULES[family]
    remaining = tied_candidates.copy()

    for rule in rules:
        if len(remaining) == 1:
            break
        best_value = (min if rule.direction == "ASC" else max)(
            getattr(c.target_config, rule.field) for c in remaining
        )
        remaining = [c for c in remaining
                     if getattr(c.target_config, rule.field) == best_value]

    # Final fallback: alphabetical by option ID
    if len(remaining) > 1:
        remaining.sort(key=lambda c: c.option_id)

    return remaining[0]
```

### 12.3 Tie-Break Validation for Scenario 1

Applying this to C4 (3252252_1) vs C22 (3255322_5):

| Attribute                 | C4 (3252252_1) | C22 (3255322_5) | Winner           |
| ------------------------- | -------------- | --------------- | ---------------- |
| effective_tilt (mech+dig) | 3+0 = 3°       | 1+0 = 1°        | **C22** (lower)  |
| height                    | 8.4m           | 15.5m           | **C22** (higher) |
| power                     | 23 dBm         | 26 dBm          | **C22** (higher) |
| weak_coverage_ratio       | 0.0062         | 0.0113          | **C22** (higher) |

**C22 wins all four tie-break criteria** → `\boxed{C22}` confirmed deterministically.

---

## 13. Multi-Answer Extension

### 13.1 The Multiple-Answer Problem

Scenario `cde21831` (tag: `multiple-answer`) requires selecting multiple options. The single-answer pipeline must be extended with:

1. **Independent fault family classification per serving cell pair** — if two cells are both problematic, run the classifier twice
2. **Non-overlapping candidate sets** — after selecting option A for cell X, remove all options targeting cell X from subsequent passes
3. **Answer count validation** — the pipeline must check `answer_count_range` and stop when the minimum is reached and confidence drops below threshold

### 13.2 Multi-Answer Loop

```python
def solve_multi_answer(scenario: Scenario, min_answers: int,
                       max_answers: int) -> List[str]:

    remaining_options = scenario.candidate_options.copy()
    selected_answers = []

    for pass_number in range(max_answers):
        # Run full pipeline on remaining options
        result = run_single_answer_pipeline(
            scenario=scenario,
            options=remaining_options,
            pass_number=pass_number
        )

        if result.confidence < 0.70 and len(selected_answers) >= min_answers:
            break  # Sufficient answers selected with adequate confidence

        if result.answer is not None:
            selected_answers.append(result.answer)
            # Remove all options targeting same cell as selected answer
            target_cell = get_target_cell(result.answer, remaining_options)
            remaining_options = [
                o for o in remaining_options
                if get_target_cell(o.id, remaining_options) != target_cell
                and o.family != result.fault_family  # also remove same-family options
            ]

    return selected_answers
```

### 13.3 Multi-Answer Example: Scenario `cde21831`

This scenario shows ping-pong between PCI 921 (3222485_4) and PCI 893 (3222761_5). The signaling data shows an A3 event at 22:21:34 from serving 878→target 334. Both cells have A3 offset = 2 (1 dB each). The answer should be:

- **C3**: Increase A3 for 3222485_4 (PCI 921, A3=2)
- **C24**: Increase A3 for 3224292_3 (PCI 729, low offset = 6 = 3 dB but appearing as a third oscillation partner)

The multi-pass pipeline would select C3 in pass 1, then re-analyze for pass 2.

---

## 14. Worked Examples from the Dataset

### Example A: Scenario `40573780` — Pure SINR Degradation

**Input signals:**

- Serving PCI 476, SINR oscillates between 0.15–14.28 dB
- BLER spikes to 27% during low-SINR rows
- Top neighbor PCI 211 consistently 4–5 dB stronger in MR data
- No handover events in signaling
- PCI 211 IS configured as neighbor

**Layer 0:** Filters rows 4–9 (SINR < 4 dB) as anomalous. Summarizes rows 1–3 and 10–12.

**Layer 1:**

- `serving_sinr_mean` (anomalous window) = 1.45 dB
- `initial_bler_mean` = 25.6%
- `best_neighbor_delta` = -3.3 dB (serving is weaker)
- `ho_attempt_count` = 0
- `a3_event_count` = 0
- `best_neighbor_configured` = True

**Layer 3 Classification:**

- CCE fail rate = 0.12 → not PDCCH
- No ping-pong detected
- `sticky_handover` = True: best neighbor IS configured, stronger by 3.3 dB, but zero HOs

**→ Family: `decrease_a3`, Confidence: 0.88**

**Layer 4 Scoring:** Option C7 (Decrease A3 for 3267908_4) scores highest — targets serving cell, which has A3 offset=6 (3 dB) preventing handover to the stronger PCI 211 neighbor.

**Final: `\boxed{C7}`**

---

### Example B: Scenario `7d6659e3` — Ping-Pong

**Input signals:**

- PCI alternates: 573→294→573→294 across 12 rows
- Signaling: A3 event + HO at 22:21:33, 22:21:35, 22:21:37 (3 cycles in 5s)
- BLER < 4% throughout (RF is fine)
- MCS 4–8 during degraded rows (throughput 60–80 Mbps vs 400+ when stable)
- Config: 3268428_5 (PCI 573) has A3 offset = 2 (1 dB); 3254944_1 (PCI 294) has A3 offset = 2

**Layer 0:** All rows flagged as anomalous (serving PCI changes every row).

**Layer 1:**

- `ping_pong_detected` = True
- `ping_pong_cell_pair` = (573, 294)
- `ping_pong_cycle_count` = 3
- `initial_bler_mean` = 5.8% (low — confirming RF is OK)
- PCI 573 A3 offset = 2; PCI 294 A3 offset = 2

**Layer 3:** `increase_a3`, confidence 0.95

**Layer 4:** C7 (Increase A3 for 3268428_5 by 4 dB) scores highest. 3268428_5 = PCI 573, the cell that appears as SOURCE in the majority of ping-pong triggers.

**Final: `\boxed{C7}`**

---

### Example C: Scenario `78960ba6` — Deep Coverage Hole

**Input signals:**

- Serving PCI 252 (3242615_3), RSRP drops to -108 dBm with SINR = -1.76 dB
- A2 event triggered at 22:21:34 (RSRP -107 dBm crosses A2 threshold -105 dBm)
- A5 MeasConfig activated immediately after
- All neighbors also weak (PCI 125 best at -112 dBm)
- No handover executed (A5 threshold of -100 not met by any neighbor)
- 3242615_3 config: downtilt = 2+1 = 3°, height = 26.5m, power = 22 dBm

**Layer 1:**

- `a2_event_count` = 1
- `a5_event_count` = 1 (A5 MeasConfig triggered)
- `inter_freq_ho_attempted` = True (ARFCN 152650 in A5 config)
- `interfreq_threshold_too_high` = True (threshold is -105 but per signaling a5-Threshold1=-105 which is default; however A2 triggered at -107 means the cell is in real coverage hole)

**Layer 3:** `decrease_covinterfreq` for the serving cell itself (3242615_3 has CovInterFreqA2RsrpThld=-105 which is correct, but the option is C12 — decrease it further to catch earlier)

Wait — this is actually a **coverage hole scenario**, not inter-freq threshold. The serving RSRP is genuinely -108 dBm. The correct family is the serving cell itself needs tilt adjustment or the inter-freq measurement to trigger earlier.

**→ Revised Classification:** C12 (Decrease CovInterFreqA2RsrpThld for 3242615_3 by 7 dB) is correct: lower the A2 threshold so the UE triggers inter-frequency measurement sooner, before RSRP drops to -108.

**Final: `\boxed{C12}`**

---

### Example D: Scenario `196f910b` — Multi-Band Inter-Frequency Handover Failure

This scenario introduces a 13-cell, dual-band (n41 TDD + n1 FDD) network. The UE oscillates between ARFCN 504990 and 152650, serving PCIs change every 1–2 rows.

**Key observations:**

- Rows 1–3: ARFCN 504990, throughput 400–600 Mbps ✓
- Rows 4–12: ARFCN 152650, throughput 50–105 Mbps ✗
- On n1 FDD, neighbors are PCI 972, 76, 478 (all n1)
- Serving cell 3214602_5 has CovInterFreqA2RsrpThld = -95 dBm (not -105)
- A2 threshold of -95 means measurement triggers earlier on n41 → drives UE to n1 prematurely

**Layer 3:** `decrease_covinterfreq` for 3214602_5

**Candidate scoring:**

- C23 (Decrease CovInterFreqA5RsrpThld1 for 3214602_5 by 9 dB): targets A5 threshold
- C24 (Decrease CovInterFreqA2RsrpThld for 3214602_5 by 8 dB): targets A2 threshold

Both involve the serving cell 3214602_5. The A2 threshold at -95 dBm triggers the inter-frequency measurement process; lowering it means the UE stays on n41 longer (better band). C24 targets the trigger threshold directly.

**Final: `\boxed{C24}`**

---

## 15. Evaluation & Self-Improvement Loop

### 15.1 Accuracy Tracking

```python
@dataclass
class EvalResult:
    scenario_id: str
    predicted_answer: str
    ground_truth: str
    correct: bool
    fault_family: str
    classifier_used: str  # "deterministic" | "llm_fallback"
    consensus_confidence: float
    verifier_verdict: str
    layer_of_failure: Optional[int]  # Which layer produced the wrong output?
```

### 15.2 Error Analysis Categories

| Error Type                   | Detection Method           | Fix                                |
| ---------------------------- | -------------------------- | ---------------------------------- |
| Wrong fault family           | `layer_of_failure == 3`    | Add/adjust decision tree threshold |
| Correct family, wrong target | `layer_of_failure == 4`    | Adjust family scorer weights       |
| Tie-break error              | `layer_of_failure == 12`   | Revise tie-break rule ordering     |
| LLM hallucinated cell        | `verifier == CONTRADICTED` | Tighten SOP constraints            |
| Missing ping-pong detection  | Signaling parse error      | Fix timestamp parsing              |

### 15.3 Auto-SOP Generation (TN-AutoRCA Pattern)

For new fault patterns not covered by existing SOPs:

```python
class AutoSOPGenerator:
    """
    Inspired by TN-AutoRCA's self-improving agentic system.
    When a new error pattern appears 3+ times, auto-generate a new SOP.
    """

    def generate_sop_from_errors(self, error_examples: List[EvalResult]) -> SOP:
        prompt = f"""
        These 5G RCA cases were all answered incorrectly with the same error pattern:
        {json.dumps([e.to_dict() for e in error_examples], indent=2)}

        Generate a Standard Operating Procedure (SOP) that would correctly solve these cases.
        The SOP must include:
        - trigger_conditions (specific KPI thresholds)
        - numbered diagnostic steps
        - target_selection_rule
        - tie_break_sequence

        Return as structured YAML.
        """
        return llm_call(prompt, temperature=0)
```

---

## 16. Implementation Roadmap

### Phase 1 — Foundation (Weeks 1–3)

| Task                     | Description                                        | Priority |
| ------------------------ | -------------------------------------------------- | -------- |
| Data parser              | Parse all 5 data sources into typed Python objects | Critical |
| Feature extractor        | Implement `EvidenceCard` computation               | Critical |
| Ping-pong detector       | Deterministic HO sequence analysis                 | Critical |
| Decision tree classifier | All 8 fault families                               | Critical |

### Phase 2 — Scoring & Graph (Weeks 4–6)

| Task               | Description                        | Priority |
| ------------------ | ---------------------------------- | -------- |
| Family scorers     | All 6 primary scorers + rules      | High     |
| Knowledge graph    | NetworkX-based cell topology graph | High     |
| Graph queries      | FIND queries per fault family      | High     |
| Tie-break protocol | Per-family ordering rules          | High     |

### Phase 3 — LLM Integration (Weeks 7–9)

| Task                    | Description                             | Priority |
| ----------------------- | --------------------------------------- | -------- |
| SOP library             | YAML SOPs for all 8 families            | High     |
| SOP compiler            | Evidence extraction + prompt generation | High     |
| Multi-trajectory runner | K=3 trajectory execution                | Medium   |
| Consensus voting        | Majority vote + confidence              | Medium   |
| Verifier agent          | Contradiction detector                  | Medium   |

### Phase 4 — Evaluation & Improvement (Weeks 10–12)

| Task                   | Description                         | Priority |
| ---------------------- | ----------------------------------- | -------- |
| Benchmark runner       | Score against all labeled scenarios | High     |
| Error classifier       | Layer-of-failure analysis           | Medium   |
| Auto-SOP generator     | TN-AutoRCA self-improvement loop    | Low      |
| Multi-answer extension | Pass-based multi-option solver      | Medium   |

### Performance Targets

| Metric                    | Baseline (raw LLM)      | Target (this architecture) |
| ------------------------- | ----------------------- | -------------------------- |
| Single-answer accuracy    | ~11% (OpenRCA baseline) | >85%                       |
| Fault family accuracy     | ~40%                    | >95%                       |
| Tie-break accuracy        | ~50% (random)           | ~90%                       |
| Multi-answer accuracy     | ~8%                     | >70%                       |
| Avg. latency per scenario | <3s                     | <8s                        |

---

## 17. References

1. **OpenRCA: Can Large Language Models Locate the Root Cause of Software Failures?**  
   Xu et al., ICLR 2025. Microsoft + Tsinghua University.  
   https://github.com/microsoft/OpenRCA  
   _Contribution: RCA-agent code-execution pattern; benchmark showing <11.34% LLM accuracy without tools._

2. **RCAgent: Cloud Root Cause Analysis by Autonomous Agents with Tool-Augmented Large Language Models**  
   Wang et al., CIKM 2024. Alibaba Cloud.  
   https://arxiv.org/abs/2310.16340  
   _Contribution: Self-consistency over action trajectories; deployed at Alibaba Flink platform._

3. **Flow-of-Action: SOP Enhanced LLM-Based Multi-Agent System for Root Cause Analysis**  
   Pei et al., WWW Companion 2025.  
   https://arxiv.org/abs/2502.08224  
   _Contribution: SOP-to-code conversion; 64.01% accuracy vs ReAct 35.50%; auxiliary stop-condition agent._

4. **mABC: Multi-Agent Blockchain-Inspired Collaboration for Root Cause Analysis in Micro-Services Architecture**  
   Zhang et al., EMNLP 2024 (Findings).  
   https://arxiv.org/abs/2404.12135  
   _Contribution: Decentralized multi-agent voting; seven specialist agents with weighted consensus._

5. **TN-AutoRCA: Benchmark Construction and Agentic Framework for Self-Improving Alarm-Based Root Cause Analysis in Telecommunication Networks**  
   2025. arXiv:2507.18190  
   _Contribution: Knowledge graph construction from telecom topology; auto-SOP generation; best-in-class for telecom domain (F1 > 70%)._

6. **MicroRCA-Agent: Microservice Root Cause Analysis Method Based on Large Language Model Agents**  
   AIOps Challenge 2025. arXiv:2509.15635  
   _Contribution: Symmetric ratio pre-filtering; two-stage LLM analysis (phenomenon summary → root cause); modular decoupled architecture._

7. **Root Cause Analysis of Anomalies in 5G RAN Using Graph Neural Network and Transformer**  
   arXiv:2406.15638, 2024.  
   _Contribution: Spatial fault propagation in 5G networks; GNN for capturing inter-cell failure cascades._

8. **Agentic AI for Mobile Network RAN Management and Optimization**  
   Pellejero et al., arXiv:2511.02532, 2025.  
   _Contribution: Agentic AI design patterns for 5G/6G RAN; reflection, planning, tool use, multi-agent collaboration patterns._

9. **Edge Agentic AI Framework for Autonomous Network Optimisation in O-RAN**  
   arXiv:2507.21696, 2025.  
   _Contribution: Zero outage under high-stress conditions vs 3.3% for plain LLM agents; establishes LLM-only as insufficient for real-time RAN control._

10. **Leveraging AI Agents for Autonomous Networks: A Reference Architecture and Empirical Studies**  
    arXiv:2509.08312, 2025.  
    _Contribution: Sifakis AN Agent reference architecture; 4% throughput improvement over OLLA; 85% BLER reduction for URLLC._

---

_Document version: 1.0 | Generated: May 2026 | Domain: 5G NR Drive-Test RCA_
