# RCA Agent Architectures: A Deep Technical Survey

### Comprehensive Analysis of Every Architecture Relevant to 5G Drive-Test Root Cause Analysis

---

> **Scope:** This document provides a detailed technical breakdown of every RCA agent architecture referenced in the hybrid 5G RCA design. Each architecture is examined independently — its origin, core innovation, internal mechanics, strengths, weaknesses, and precise applicability to the 5G drive-test problem domain. The document then closes with a synthesis showing how each system contributes a specific layer to the hybrid design.

---

## Table of Contents

1. [OpenRCA / RCA-Agent (Microsoft + Tsinghua, ICLR 2025)](#1-openrca--rca-agent)
2. [RCAgent (Alibaba Cloud, CIKM 2024)](#2-rcagent)
3. [Flow-of-Action (WWW 2025)](#3-flow-of-action)
4. [mABC — Multi-Agent Blockchain-Inspired Collaboration (EMNLP 2024)](#4-mabc)
5. [MicroRCA-Agent (AIOps Challenge 2025)](#5-microrca-agent)
6. [TN-AutoRCA (Telecom-Specific, 2025)](#6-tn-autorca)
7. [GNN + Transformer for 5G RAN RCA (2024)](#7-gnn--transformer-for-5g-ran-rca)
8. [O-RAN Edge Agentic AI (2025)](#8-o-ran-edge-agentic-ai)
9. [Agentic AI for RAN Management (UPM, 2025)](#9-agentic-ai-for-ran-management)
10. [SpecRCA — Hypothesize-Then-Verify (2025)](#10-specrca)
11. [TAMO — Multi-Modality Tool-Assisted Agent (2025)](#11-tamo)
12. [Cloud Atlas — Causal Insight for Cloud Faults (2024)](#12-cloud-atlas)
13. [Resolve AI — Continuous SRE Agent (2025)](#13-resolve-ai)
14. [Synthesis: How Each Architecture Maps to the Hybrid Design](#14-synthesis)
15. [Comparative Analysis Table](#15-comparative-analysis-table)
16. [References](#16-references)

---

## 1. OpenRCA / RCA-Agent

**Full Title:** _OpenRCA: Can Large Language Models Locate the Root Cause of Software Failures?_  
**Authors:** Xu et al. (Microsoft Research Asia + Tsinghua University)  
**Venue:** ICLR 2025  
**Code:** https://github.com/microsoft/OpenRCA

---

### 1.1 Origin and Motivation

OpenRCA emerged from a gap identified by Microsoft researchers: while LLMs had been extensively evaluated on software _development_ tasks (code generation, bug fixing), almost no rigorous evaluation existed for the _post-deployment_ phase — the period where failures actually affect users. Prior work either used proprietary datasets with manual evaluation, or repurposed general benchmarks that lacked the telemetry richness of real production incidents.

The paper introduced both a **benchmark** and a **baseline agent architecture**, making it one of the few systems in this survey that can be evaluated against a standardized leaderboard.

---

### 1.2 The Benchmark: What Makes It Hard

OpenRCA contains:

- **335 real failure cases** from three enterprise software systems
- **Over 68 GB of heterogeneous telemetry** (logs, metrics, traces)
- **Three root cause elements** per case: originating component, start time, and failure reason
- **Evaluation metric:** strict full-match (all three elements must be correct — partial credit = 0)

The key finding: **even the best-performing LLMs without specialized tools solved only 11.34% of cases.** This number is not a ceiling — it is the baseline for a naïve "dump everything into context and ask" approach. It establishes that raw LLM capability is radically insufficient for production RCA.

The failure analysis identified three root causes for poor LLM performance:

1. **Context length**: Each case involves thousands of log lines, metric time-series, and trace graphs. Raw context exceeds most model limits.
2. **Modality mismatch**: Metrics are numerical time-series, traces are graphs, logs are semi-structured text. LLMs trained on text cannot natively reason across all three simultaneously.
3. **Dependency comprehension**: Identifying that component A caused component B's failure requires understanding the software's call graph — knowledge not present in the telemetry itself.

---

### 1.3 The RCA-Agent Architecture

The baseline agent introduced in the paper addresses all three problems through a single elegant mechanism: **use Python code generation to retrieve and filter data, rather than feeding raw data to the LLM.**

```
┌─────────────────────────────────────────────────────┐
│                   FAILURE QUERY                      │
│  "Service checkout degraded at 14:32. Find root     │
│   cause component, start time, and failure reason." │
└──────────────────────┬──────────────────────────────┘
                       │
          ┌────────────▼─────────────┐
          │   CODE GENERATION STEP   │
          │                          │
          │  LLM generates Python    │
          │  to query telemetry:     │
          │  - filter_logs(          │
          │      service="checkout", │
          │      level="ERROR",      │
          │      window="14:25-14:40"│
          │    )                     │
          │  - get_metrics(          │
          │      component="db",     │
          │      metric="latency_p99"│
          │    )                     │
          └────────────┬─────────────┘
                       │
          ┌────────────▼─────────────┐
          │   PYTHON EXECUTION       │
          │                          │
          │  Runs generated code     │
          │  against telemetry API   │
          │  Returns compact result  │
          │  (not 68GB raw data)     │
          └────────────┬─────────────┘
                       │
          ┌────────────▼─────────────┐
          │   REASONING STEP         │
          │                          │
          │  LLM receives compact    │
          │  filtered output and     │
          │  reasons over it to      │
          │  identify root cause     │
          └────────────┬─────────────┘
                       │
          ┌────────────▼─────────────┐
          │   STRUCTURED OUTPUT      │
          │                          │
          │  { component, time,      │
          │    failure_reason }      │
          └──────────────────────────┘
```

The loop can repeat: if the first code query doesn't yield enough information, the LLM generates a follow-up query targeting a different component or time window.

---

### 1.4 Key Technical Innovations

**Code-as-context-manager:** Instead of the LLM reading 10,000 log lines, it writes `filter_logs(level="ERROR", window=...)` and gets back 12 relevant lines. The LLM acts as a query planner, not a data reader.

**Scalable reasoning:** Because the retrieved data is always compact, the approach scales to arbitrarily large telemetry datasets. Adding more historical data doesn't degrade performance — it only makes the retrieval more valuable.

**Tool abstraction layer:** The agent is given typed tool descriptions:

```python
def filter_logs(service: str, level: str = "ALL",
                window: tuple[datetime, datetime] = None,
                keyword: str = None) -> list[LogEntry]:
    """Returns log entries matching the given criteria."""

def get_dependency_trace(trace_id: str) -> DependencyGraph:
    """Returns the full call graph for a given trace ID."""

def get_metric_timeseries(component: str, metric: str,
                          window: tuple[datetime, datetime]) -> TimeSeries:
    """Returns time-series data for a given metric."""
```

This tool layer is what makes the approach privacy-preserving: Alibaba and Microsoft can deploy the agent internally without sending raw operational data to an external LLM API.

---

### 1.5 Limitations

- The approach is **retrieval-bounded**: if the right data cannot be queried with the available tools, no amount of LLM reasoning can compensate.
- The benchmark uses **strict full-match scoring** — getting 2 of 3 root cause elements right scores the same as getting all wrong. This is realistic for production use but makes ablation studies hard to interpret.
- The agent has **no memory between cases** — it cannot learn from prior similar failures without explicit RAG integration.
- The Python execution environment creates a **security surface** that requires sandboxing in production.

---

### 1.6 Applicability to 5G Drive-Test RCA

**Direct mapping:**

- The code-generation pattern maps exactly to 5G data. Instead of querying log databases, the agent writes pandas queries over the five data sources (user-plane, config, signaling, traffic, MR).
- The "compact retrieval" philosophy solves the context problem: instead of feeding all 12 user-plane rows and 30 columns, the agent writes `compute_sinr_variance(user_plane_df, window="anomalous")` and gets back `{"mean": 1.45, "std": 5.2, "anomalous_rows": 6}`.

**Gap:** OpenRCA was designed for cloud software failures, not RF physics. It has no concept of fault families, antenna tilt, or A3 offset. The tool library would need to be rebuilt entirely for 5G. The benchmark provides infrastructure but not domain knowledge.

---

## 2. RCAgent

**Full Title:** _RCAgent: Cloud Root Cause Analysis by Autonomous Agents with Tool-Augmented Large Language Models_  
**Authors:** Wang et al. (Alibaba Cloud, DAMO Academy)  
**Venue:** CIKM 2024  
**Deployment:** Live at Alibaba Cloud's Real-time Compute Platform for Apache Flink

---

### 2.1 Origin and Motivation

RCAgent was built to solve a specific operational problem at Alibaba Cloud: the existing rule-based RCA system could only handle failure patterns that engineers had anticipated and manually encoded. Novel failures — which account for a significant fraction of production incidents — fell through the rules entirely, requiring manual investigation by senior engineers.

The authors' key insight was that LLMs already possess substantial knowledge about distributed systems, databases, and infrastructure from their training data. The challenge was not knowledge — it was **grounding that knowledge in real-time operational data** while managing the noisy, high-volume nature of cloud telemetry.

---

### 2.2 Core Architecture: Tool-Augmented ReAct

RCAgent extends the ReAct (Reason + Act) paradigm with a suite of domain-specific enhancements:

```
┌─────────────────────────────────────────────────────────┐
│                    ALERT EVENT                           │
│  "Flink job latency_p99 exceeded 5s threshold at 03:17" │
└────────────────────────┬────────────────────────────────┘
                         │
         ┌───────────────▼──────────────────────┐
         │           CONTEXT LOADER             │
         │  - Alert metadata                    │
         │  - Domain knowledge injection        │
         │    (Flink architecture, common       │
         │     failure patterns, runbook hints) │
         │  - Historical similar incidents      │
         │    (RAG over past RCA reports)       │
         └───────────────┬──────────────────────┘
                         │
         ┌───────────────▼──────────────────────┐
         │        REACT LOOP (max N steps)      │
         │                                      │
         │  ┌─────────────────────────────┐    │
         │  │  THOUGHT                    │    │
         │  │  "The latency spike started │    │
         │  │   at 03:15. I should check  │    │
         │  │   GC logs on the TM nodes." │    │
         │  └──────────────┬──────────────┘    │
         │                 │                    │
         │  ┌──────────────▼──────────────┐    │
         │  │  ACTION                     │    │
         │  │  query_logs(                │    │
         │  │    component="TaskManager", │    │
         │  │    pattern="GC",            │    │
         │  │    window=(03:10, 03:20)    │    │
         │  │  )                          │    │
         │  └──────────────┬──────────────┘    │
         │                 │                    │
         │  ┌──────────────▼──────────────┐    │
         │  │  OBSERVATION                │    │
         │  │  "Found 47 GC pause events  │    │
         │  │   avg=2.1s, max=4.8s"       │    │
         │  └──────────────┬──────────────┘    │
         │                 │ (loop repeats)     │
         └─────────────────┼────────────────────┘
                           │
         ┌─────────────────▼──────────────────────┐
         │      SELF-CONSISTENCY AGGREGATION       │
         │                                        │
         │  Run entire ReAct loop K=5 times       │
         │  (different random seeds)              │
         │                                        │
         │  Trajectory 1: → GC pressure on TM-3  │
         │  Trajectory 2: → GC pressure on TM-3  │
         │  Trajectory 3: → Network timeout       │
         │  Trajectory 4: → GC pressure on TM-3  │
         │  Trajectory 5: → GC pressure on TM-3  │
         │                                        │
         │  Vote: 4/5 → GC pressure on TM-3 ✓    │
         └─────────────────┬──────────────────────┘
                           │
         ┌─────────────────▼──────────────────────┐
         │              FINAL OUTPUT               │
         │  Root cause, solution, evidence,        │
         │  responsible team, remediation steps    │
         └────────────────────────────────────────┘
```

---

### 2.3 The Self-Consistency Innovation

The most novel contribution of RCAgent is applying **trajectory-level Self-Consistency**, not just answer-level. Standard Self-Consistency (Wang et al., 2022) generates K answers to the same question and takes a majority vote. RCAgent extends this to the entire reasoning trajectory:

- Each trajectory independently explores the problem space
- Different trajectories may take different tool-call paths (one checks GC logs first, another checks network metrics first)
- The final answer vote is taken over the K trajectory endpoints, not over K parallel single-step answers

This matters because in RCA, the **path matters as much as the destination**. A trajectory that correctly identifies GC pressure by following the call chain is more reliable than one that guesses GC pressure from a surface pattern. Majority vote over trajectories implicitly rewards trajectories that converge on the same evidence.

---

### 2.4 Context Management Techniques

RCAgent addresses the noisy, high-volume cloud telemetry problem with three techniques:

**Relevance-filtered tool output:** Each tool call returns at most N results, ranked by relevance to the current thought. If the LLM is thinking about GC, the log query ranks GC-related entries first.

**Stabilization through templated thoughts:** The ReAct thought format is constrained to prevent derailing:

```
Thought: [Current hypothesis]. Evidence so far: [summary].
Next step: [specific data to retrieve to confirm/reject hypothesis].
```

**Domain knowledge injection:** Before the ReAct loop, the system injects a knowledge block:

```
Flink common failure patterns:
- GC pressure: check TM logs for GC pauses > 500ms; check heap usage > 85%
- Checkpoint timeout: check JM logs for checkpoint duration; check network throughput
- Data skew: check subtask backpressure metrics across parallel instances
```

This prevents the LLM from having to recall domain knowledge under reasoning pressure.

---

### 2.5 Limitations

- **Privacy requirement drives internal deployment:** RCAgent explicitly runs on an internally deployed model to avoid sending cloud operational data to external APIs. This means deployment requires hosting a capable LLM (7B+ parameters), which has infrastructure cost.
- **K trajectories = K × latency:** Running 5 trajectories multiplies LLM call time by ~5×. This is acceptable for post-incident analysis but too slow for real-time alerting.
- **ReAct can loop:** Without a strong stop condition, the ReAct loop can keep generating tool calls that refine without resolving. The paper caps at N steps, but N is a hyperparameter that requires tuning per environment.

---

### 2.6 Applicability to 5G Drive-Test RCA

**Direct mapping:**

- Self-Consistency over trajectories is directly applicable. For each 5G scenario, run the SOP-guided reasoning K=3 times and take a majority vote. Unlike cloud RCA, 3 trajectories is sufficient because the problem is more constrained (24 options, 8 families).
- The domain knowledge injection pattern maps to the SOP library: inject fault-family rules before the ReAct loop starts.

**Gap:** The full ReAct loop is unnecessary for 5G RCA because the problem is more structured. The tool-call exploration phase (which drives latency) can be replaced by the deterministic feature extraction layer, with the LLM only involved for the final reasoning step.

---

## 3. Flow-of-Action

**Full Title:** _Flow-of-Action: SOP Enhanced LLM-Based Multi-Agent System for Root Cause Analysis_  
**Authors:** Pei et al. (Tsinghua University, Microsoft Research)  
**Venue:** WWW Companion 2025  
**Key Result:** 64.01% accuracy vs ReAct baseline of 35.50%

---

### 3.1 Origin and Motivation

Flow-of-Action was born from a practical observation made by SREs at a major internet company: when an experienced engineer investigates an incident, they follow a **Standard Operating Procedure** — a documented checklist of diagnostic steps specific to the failure type. Junior engineers without SOPs take 3–5× longer and make more errors. Yet the AI systems available at the time (ReAct-based agents) had no concept of SOPs — they improvised each investigation from scratch.

The paper's central hypothesis: _"By explicitly summarizing the diagnosis steps of SREs, SOP imposes constraints on LLMs at crucial junctures, guiding the RCA process towards the correct trajectory."_

---

### 3.2 Architecture Overview

```
┌────────────────────────────────────────────────────────────┐
│                      INCIDENT ALERT                         │
└───────────────────────────┬────────────────────────────────┘
                            │
           ┌────────────────▼──────────────────┐
           │         SOP FLOW SUBSYSTEM         │
           │                                    │
           │  ┌─────────────────────────────┐  │
           │  │  Tool 1: SOP Retrieval       │  │
           │  │  "Find SOPs relevant to      │  │
           │  │   this incident type"        │  │
           │  │  → RAG over SOP knowledge    │  │
           │  │    base (vectorDB)           │  │
           │  └──────────────┬──────────────┘  │
           │                 │                  │
           │  ┌──────────────▼──────────────┐  │
           │  │  Tool 2: SOP Auto-Generator  │  │
           │  │  If no SOP found:            │  │
           │  │  "Generate a new SOP from    │  │
           │  │   incident description +     │  │
           │  │   domain knowledge"          │  │
           │  └──────────────┬──────────────┘  │
           │                 │                  │
           │  ┌──────────────▼──────────────┐  │
           │  │  Tool 3: SOP-to-Code         │  │
           │  │  "Convert SOP steps into     │  │
           │  │   executable diagnostic      │  │
           │  │   code / tool calls"         │  │
           │  └──────────────┬──────────────┘  │
           └─────────────────┼──────────────────┘
                             │  SOP as executable flow
           ┌─────────────────▼──────────────────┐
           │          MAIN AGENT                 │
           │                                     │
           │  Executes SOP steps sequentially,   │
           │  collecting evidence at each step.  │
           │  SOP acts as a guardrail —          │
           │  agent cannot deviate from          │
           │  prescribed diagnostic path.        │
           └─────────────────┬───────────────────┘
                             │
           ┌─────────────────▼──────────────────┐
           │         AUXILIARY AGENTS            │
           │                                     │
           │  ┌──────────────────────────────┐  │
           │  │  Noise Filter Agent           │  │
           │  │  Removes irrelevant signals   │  │
           │  │  from SOP execution output    │  │
           │  └──────────────────────────────┘  │
           │  ┌──────────────────────────────┐  │
           │  │  Search-Space Narrower        │  │
           │  │  Eliminates candidate root    │  │
           │  │  causes as evidence builds    │  │
           │  └──────────────────────────────┘  │
           │  ┌──────────────────────────────┐  │
           │  │  Stop Condition Agent         │  │
           │  │  Monitors evidence quality.   │  │
           │  │  Signals DONE when enough     │  │
           │  │  evidence has been collected. │  │
           │  └──────────────────────────────┘  │
           └─────────────────┬───────────────────┘
                             │
           ┌─────────────────▼──────────────────┐
           │          ROOT CAUSE ANSWER          │
           └────────────────────────────────────┘
```

---

### 3.3 The SOP Mechanism in Detail

An SOP in Flow-of-Action is a structured document:

```yaml
sop_id: database_connection_pool_exhaustion
trigger_patterns:
  - "connection pool timeout"
  - "max connections exceeded"
  - "JDBC connection refused"

diagnostic_steps:
  1:
    description: "Check active connection count vs pool limit"
    tool_call: "query_metric(service='{service}', metric='db.connections.active')"
    decision: "IF active > 0.9 × limit: GOTO step 3; ELSE: GOTO step 2"

  2:
    description: "Check for connection leaks (long-held connections)"
    tool_call: "query_metric(service='{service}', metric='db.connections.duration_p99')"
    decision: "IF duration_p99 > 30s: root_cause='connection_leak'; STOP"

  3:
    description: "Check query execution times"
    tool_call: "query_metric(service='{service}', metric='db.query.duration_p99')"
    decision: "IF duration_p99 > 5s: root_cause='slow_queries'; STOP"
    additional: "Also retrieve top-5 slow queries with EXPLAIN ANALYZE"

resolution_guidance:
  connection_leak: "Check for missing connection.close() in error paths"
  slow_queries: "Add index on most common slow query predicates"
  pool_undersized: "Increase pool max_connections; review connection lifecycle"
```

The SOP-to-Code converter transforms these steps into actual Python/bash tool calls, which the main agent executes in sequence. This prevents the hallucination problem in ReAct: the LLM cannot "decide" to check irrelevant metrics because the SOP defines what to check.

---

### 3.4 Why 64% vs 35.5%: The Mechanism

The accuracy improvement comes from three specific behavioral changes:

**1. Hallucination reduction:** Free-form ReAct frequently invents plausible-sounding but non-existent metrics (e.g., `service.throughput.adjusted_for_traffic_pattern`). The SOP constrains tool calls to pre-validated templates.

**2. Diagnostic sequence preservation:** Some failures are only diagnosable in a specific order (check A before B because A's result determines whether B is relevant). ReAct often checks in the wrong order. SOPs enforce the correct sequence.

**3. Premature convergence prevention:** ReAct tends to converge on the first plausible hypothesis. The stop-condition agent prevents this by requiring the agent to complete a minimum evidence threshold before concluding.

---

### 3.5 Limitations

- **SOP coverage gap:** Incidents not covered by any SOP must use the auto-generator, which is less reliable than hand-crafted SOPs. The paper reports that auto-generated SOPs have ~30% lower accuracy than curated ones.
- **SOP maintenance burden:** As systems evolve, SOPs go stale. The paper does not address SOP versioning or freshness decay.
- **Sequential execution:** The SOP steps execute sequentially by design, which can be slow for SOPs with many steps. Unlike RCAgent's parallel trajectories, Flow-of-Action cannot parallelize diagnostic steps within a single SOP.

---

### 3.6 Applicability to 5G Drive-Test RCA

**Direct mapping — this is the most applicable architecture to the 5G problem.** The eight fault families are essentially eight SOPs written by network engineers:

```yaml
sop_id: decrease_covinterfreq
trigger_conditions:
  a2_event_count: ">= 2"
  a5_event_count: ">= 1"
  low_tilt_neighbor_exists: "true"

diagnostic_steps:
  1: "Confirm A2/A5 events in signaling data"
  2: "Enumerate non-serving cells with A2 threshold >= -100 dBm"
  3: "Filter: exclude serving cell, exclude MR best neighbor"
  4: "Score by: effective_tilt ASC, height DESC, power DESC"
  5: "Select top candidate"
  6: "Match to option in candidate list"
```

The main gap is that the 5G SOPs don't need an auto-generator (the fault families are well-defined) and the stop condition is simpler (stop when a matching option is found with confidence > threshold).

---

## 4. mABC

**Full Title:** _mABC: Multi-Agent Blockchain-Inspired Collaboration for Root Cause Analysis in Micro-Services Architecture_  
**Authors:** Zhang et al.  
**Venue:** EMNLP 2024 (Findings)

---

### 4.1 Origin and Motivation

mABC was designed for one of the hardest variants of RCA: **microservice fault propagation**, where a failure in service I propagates through G→D→A, and the symptom is observed at A while the root cause is at I. Existing approaches either used invocation-based methods (only examine neighboring services) or trace-based methods (examine all services in the trace). Both had single points of failure: one misidentification early in the chain could derail the entire analysis.

The blockchain inspiration came from distributed consensus mechanisms: in a distributed system, no single node can be trusted absolutely, but a majority of independently reasoning nodes converges on the correct answer. Applied to RCA: no single specialist agent's opinion should determine the final answer, but a consensus of independently reasoning specialists should.

---

### 4.2 The Seven Specialist Agents

The core innovation is decomposing RCA into seven independent specialist roles:

```
┌──────────────────────────────────────────────────────────────────┐
│                         ALERT EVENT                               │
└──────────────────────────────────┬───────────────────────────────┘
                                   │ (broadcast to all agents)
          ┌───────────────┬────────┴──────────┬───────────────┐
          │               │                   │               │
    ┌─────▼─────┐   ┌─────▼─────┐     ┌──────▼────┐   ┌──────▼────┐
    │   AGENT 1  │   │  AGENT 2  │     │  AGENT 3  │   │  AGENT 4  │
    │            │   │           │     │           │   │           │
    │   Log      │   │  Metric   │     │   Trace   │   │  Config   │
    │  Analyst   │   │  Analyst  │     │  Analyst  │   │  Analyst  │
    └─────┬─────┘   └─────┬─────┘     └──────┬────┘   └──────┬────┘
          │               │                   │               │
          └───────────────┴────────┬──────────┴───────────────┘
                                   │
          ┌───────────────┬────────┴──────────┬
          │               │                   │
    ┌─────▼─────┐   ┌─────▼─────┐     ┌──────▼────┐
    │  AGENT 5  │   │  AGENT 6  │     │  AGENT 7  │
    │           │   │           │     │           │
    │ Topology  │   │ Historical│     │   Code    │
    │  Analyst  │   │ RCA Agent │     │  Analyst  │
    └─────┬─────┘   └─────┬─────┘     └──────┬────┘
          │               │                   │
          └───────────────┴────────┬──────────┘
                                   │
          ┌────────────────────────▼──────────────────────┐
          │          BLOCKCHAIN-INSPIRED CONSENSUS         │
          │                                               │
          │  Each agent submits:                          │
          │  {                                            │
          │    "root_cause": "service-I",                 │
          │    "confidence": 0.87,                        │
          │    "evidence": ["log entry X", "metric Y"],   │
          │    "reasoning_hash": "sha256(reasoning_path)" │
          │  }                                            │
          │                                               │
          │  Voting: weighted by confidence               │
          │  Blockchain aspect: immutable audit trail     │
          │  of each agent's reasoning (non-repudiation)  │
          └────────────────────────┬──────────────────────┘
                                   │
          ┌────────────────────────▼──────────────────────┐
          │                FINAL ANSWER                    │
          │  + Per-agent dissenting opinions               │
          │  + Full audit trail for SRE review             │
          └───────────────────────────────────────────────┘
```

---

### 4.3 The Blockchain Metaphor Unpacked

The "blockchain-inspired" label is more architectural than cryptographic. The key properties borrowed from blockchain:

**Decentralization:** No single central authority makes the RCA decision. The consensus emerges from independent agents, preventing any single agent's hallucination from dominating.

**Immutability:** Each agent's reasoning is logged with a content hash, creating a tamper-evident audit trail. SREs can review exactly what evidence each agent examined and what conclusion it drew.

**Byzantine fault tolerance:** If 2 out of 7 agents hallucinate a wrong root cause, the remaining 5 agents' consensus overrides them — analogous to how a Byzantine-fault-tolerant distributed system tolerates f faulty nodes out of 3f+1 total.

**Non-repudiation:** Each agent cannot retroactively change its opinion after the consensus is formed. This prevents post-hoc rationalization.

---

### 4.4 Agent Specialization Details

```python
AGENT_SPECIALIZATIONS = {
    "log_analyst": {
        "data_source": "service_logs",
        "focus": ["ERROR", "WARN", "FATAL", "exception traces"],
        "tools": ["search_logs", "parse_stack_trace", "correlate_log_sequences"],
        "system_prompt_injection": "You specialize in log pattern analysis..."
    },
    "metric_analyst": {
        "data_source": "prometheus_metrics",
        "focus": ["latency_p99", "error_rate", "saturation", "traffic"],
        "tools": ["query_timeseries", "detect_anomaly", "compute_correlation"],
        "system_prompt_injection": "You specialize in metric anomaly detection..."
    },
    "trace_analyst": {
        "data_source": "distributed_traces",
        "focus": ["span_duration", "error_spans", "dependency_graph"],
        "tools": ["get_trace", "find_bottleneck_span", "trace_graph_traversal"],
        "system_prompt_injection": "You specialize in distributed trace analysis..."
    },
    "config_analyst": {
        "data_source": "configuration_management_db",
        "focus": ["recent_deployments", "config_diffs", "feature_flags"],
        "tools": ["get_recent_changes", "diff_configs", "check_rollout_status"],
        "system_prompt_injection": "You specialize in configuration change impact..."
    },
    "topology_analyst": {
        "data_source": "service_dependency_graph",
        "focus": ["upstream_dependencies", "downstream_impact", "critical_path"],
        "tools": ["traverse_dependency_graph", "find_critical_path", "identify_blast_radius"],
        "system_prompt_injection": "You specialize in service topology..."
    },
    "historical_rca_agent": {
        "data_source": "past_incident_database",
        "focus": ["similar_past_incidents", "known_patterns", "previous_resolutions"],
        "tools": ["semantic_search_incidents", "retrieve_postmortem", "pattern_match"],
        "system_prompt_injection": "You specialize in pattern matching with historical incidents..."
    },
    "code_analyst": {
        "data_source": "source_code_repository",
        "focus": ["recent_commits", "error_handling_paths", "resource_management"],
        "tools": ["search_commits", "analyze_diff", "find_resource_leaks"],
        "system_prompt_injection": "You specialize in source code analysis..."
    }
}
```

---

### 4.5 Limitations

- **7× LLM calls per incident:** Even with parallelization, this is expensive in both latency and API cost. The paper does not provide latency benchmarks.
- **Coordination overhead:** Managing seven agents, collecting all votes, and running consensus adds architectural complexity that may not be warranted for simpler incidents.
- **Redundant evidence:** Multiple agents may surface the same evidence (e.g., both log and trace analysts find the same error), which inflates confidence without adding new information.

---

### 4.6 Applicability to 5G Drive-Test RCA

**High applicability for parallel evidence collection.** Map the seven agents to 5G data sources:

| mABC Agent       | 5G Equivalent                                            |
| ---------------- | -------------------------------------------------------- |
| Log Analyst      | Signaling Event Analyst (A2/A3/A5/HO events)             |
| Metric Analyst   | User-Plane KPI Analyst (SINR, BLER, MCS)                 |
| Trace Analyst    | MR Data Analyst (neighbor RSRP rankings)                 |
| Config Analyst   | Network Configuration Analyst (tilt, power, A3 offsets)  |
| Topology Analyst | Cell Topology Analyst (neighbor relations, KG traversal) |
| Historical RCA   | Past Scenario Pattern Matcher                            |
| Code Analyst     | Traffic Counter Analyst (hourly PRB, CCE rates)          |

The consensus mechanism is directly applicable to the C4 vs C22 tie-breaking problem: each specialist independently votes on the most appropriate candidate, and the physical-evidence specialists (Config, Topology) should reliably select C22.

---

## 5. MicroRCA-Agent

**Full Title:** _MicroRCA-Agent: Microservice Root Cause Analysis Method Based on Large Language Model Agents_  
**Authors:** (AIOps Challenge 2025 submission)  
**Venue:** 2025 (8th) CCF International AIOps Challenge

---

### 5.1 Origin and Motivation

MicroRCA-Agent was developed as a competition solution for the AIOps Challenge, a benchmark specifically designed for microservice RCA. The team's core insight was that **context quality matters more than context quantity** for LLM performance. Feeding the LLM a 50,000-token telemetry dump produces worse results than feeding it a carefully filtered 500-token summary.

---

### 5.2 Architecture: Statistical Pre-Filter → Two-Stage LLM

```
┌──────────────────────────────────────────────────────────────┐
│                    RAW TELEMETRY INPUT                        │
│  Metrics: 500+ time series, 1-hour window                    │
│  Logs: 10,000+ entries                                       │
│  Traces: 1,000+ spans                                        │
└─────────────────────────────┬────────────────────────────────┘
                              │
           ┌──────────────────▼────────────────────┐
           │        SYMMETRIC RATIO FILTER          │
           │                                        │
           │  For each metric time series M:        │
           │  1. Split into normal window W_n        │
           │     and fault window W_f               │
           │  2. Compute:                           │
           │     μ_n = mean(W_n), σ_n = std(W_n)   │
           │     μ_f = mean(W_f)                    │
           │  3. Symmetric ratio:                   │
           │     SR = |μ_f - μ_n| / (σ_n + ε)      │
           │  4. IF SR < threshold:                 │
           │     → Label as NORMAL, summarize only  │
           │  5. IF SR >= threshold:                │
           │     → Label as ANOMALOUS, retain full  │
           │                                        │
           │  Result: 90%+ of metrics filtered out  │
           │  as normal; 10% retained as anomalous  │
           └──────────────────┬────────────────────┘
                              │ Compact anomalous data
           ┌──────────────────▼────────────────────┐
           │   STAGE 1 LLM: PHENOMENON SUMMARIZER   │
           │                                        │
           │  Input: Filtered anomalous metrics,    │
           │         filtered logs, APM data        │
           │                                        │
           │  Task: Summarize what is happening     │
           │  at each service level and pod level.  │
           │                                        │
           │  Output per service:                   │
           │  "service-A: latency_p99 increased     │
           │   from 12ms to 890ms at T+0:03.        │
           │   pod-7 shows 15x normal error rate.   │
           │   Database calls timing out."          │
           │                                        │
           │  Output per database component:        │
           │  "TiDB: connection pool 94% utilized.  │
           │   Query execution p99 = 4.2s.          │
           │   Lock wait time elevated."            │
           └──────────────────┬────────────────────┘
                              │ Per-service/pod summaries
           ┌──────────────────▼────────────────────┐
           │   STAGE 2 LLM: ROOT CAUSE LOCALIZER    │
           │                                        │
           │  Input: All Stage 1 summaries          │
           │         (compact, human-readable)      │
           │                                        │
           │  Task: Cross-component correlation     │
           │  "service-A's latency spike at T+0:03  │
           │   coincides with TiDB connection pool  │
           │   exhaustion. TiDB slow queries began  │
           │   at T+0:01. Most likely root cause:   │
           │   TiDB slow query → pool exhaustion    │
           │   → service-A timeout."                │
           │                                        │
           │  Output: root cause + causal chain     │
           └──────────────────┬────────────────────┘
                              │
           ┌──────────────────▼────────────────────┐
           │     ROOT CAUSE + REMEDIATION           │
           └────────────────────────────────────────┘
```

---

### 5.3 The Two-Stage Decomposition

The key architectural insight is separating **what is happening** (Stage 1) from **why it's happening** (Stage 2). This decomposition matters because:

- Stage 1 can be run in parallel for all components simultaneously
- Stage 1 summaries are compact (~50 tokens per component vs ~5,000 tokens of raw metrics)
- Stage 2 reasons over summaries, not raw data, making the cross-component correlation tractable
- The two stages use different prompting strategies: Stage 1 is descriptive (summarize), Stage 2 is causal (explain)

The paper noted that _"organically integrating service/instance and container/node perspectives while preserving the correlation between business operations and infrastructure at the phenomenon level"_ was critical. In other words, Stage 1 must preserve temporal relationships in its summaries — "latency increased AT T+0:03" rather than just "latency increased" — so Stage 2 can reason about causality.

---

### 5.4 The Symmetric Ratio Test

The statistical filter is mathematically simple but practically powerful:

```python
def symmetric_ratio(normal_window: np.ndarray,
                    fault_window: np.ndarray) -> float:
    """
    Computes how different the fault window distribution is
    from the normal window distribution.

    Returns 0.0 = identical distributions (normal)
    Returns >>1.0 = very different distributions (anomalous)
    """
    mu_n = np.mean(normal_window)
    sigma_n = np.std(normal_window) + 1e-6  # epsilon prevents division by zero
    mu_f = np.mean(fault_window)

    # Symmetric: we use the normal window's std as the reference scale
    return abs(mu_f - mu_n) / sigma_n
```

A threshold of SR ≥ 2.0 (roughly 2 standard deviations from normal) typically retains about 5–15% of metrics as anomalous, reducing context by 85–95%.

---

### 5.5 Modular Architecture Benefits

The paper explicitly designed for modularity: _"Functional modules (log extraction, trace detection, metric summarization, root cause analysis) are decoupled from one another, allowing for independent deployment or on-demand combination."_

This means:

- The statistical filter can be upgraded independently of the LLM stages
- New data sources (e.g., infrastructure events) can be added as new Stage 1 modules
- The Stage 2 localizer can be swapped for a different model without retraining Stage 1

---

### 5.6 Applicability to 5G Drive-Test RCA

**The statistical filter is the single most portable component from this architecture.** Applied to the 5G user-plane data:

- Normal window: first 3 rows (before degradation begins)
- Fault window: each subsequent row
- SR filter retains only rows where SINR, BLER, or throughput deviate significantly
- Result: 12 raw rows → 5–7 anomalous rows → ~50% context reduction

The two-stage decomposition also maps well:

- Stage 1: Per-source summaries (signaling: "2 A2 events, 3 A3 events, 3 HO cycles"; user-plane: "SINR drops to <2 dB in rows 4-9"; config: "serving cell A3 offset = 6 half-dB")
- Stage 2: Cross-source correlation ("A3 events align with SINR drops; A3 offset of 3 dB is too low given the 4 dB RSRP delta to neighbor")

---

## 6. TN-AutoRCA

**Full Title:** _TN-AutoRCA: Benchmark Construction and Agentic Framework for Self-Improving Alarm-Based Root Cause Analysis in Telecommunication Networks_  
**Venue:** 2025  
**arXiv:** 2507.18190  
**Significance:** The only architecture in this survey **natively designed for telecom networks**

---

### 6.1 Origin and Motivation

TN-AutoRCA addresses a gap that all other architectures ignore: **telecom RCA is fundamentally different from cloud software RCA.** The differences are not superficial:

- Telecom faults are **multi-label classification problems over graph-structured data** (not binary fault detection)
- Telecom alarm storms — hundreds of correlated alarms triggered by a single root fault — have no equivalent in microservice RCA
- The topological dependencies of network infrastructure (base station → sector → UE) are hardware-physical, not software-logical
- The benchmark for telecom RCA did not exist before TN-AutoRCA

The paper introduced:

1. **TN-RCA530**: 530 real fault scenarios from telecommunications networks, constructed from expert-validated Knowledge Graphs — the first publicly accessible benchmark for telecom alarm RCA
2. **Auto-RCA**: A self-improving agentic framework that iteratively refines its code-based diagnostic solution

---

### 6.2 Knowledge Graph Construction

The centerpiece of TN-AutoRCA is transforming raw telecom topology and alarm data into a structured Knowledge Graph:

```
Raw Inputs:
  - Network topology (which devices connect to which)
  - Historical alarm records (type, time, severity, device)
  - Expert-validated root cause labels

Knowledge Graph Nodes:
  ┌─────────────────────────────────────────────┐
  │  Node types:                                 │
  │  - gNodeB (base station)                    │
  │  - Cell (sector of gNodeB)                  │
  │  - Transmission link                        │
  │  - Core network element                     │
  │  - UE (when applicable)                     │
  └─────────────────────────────────────────────┘

Knowledge Graph Edges:
  ┌─────────────────────────────────────────────┐
  │  Edge types:                                 │
  │  - SERVES (gNodeB → Cell)                   │
  │  - CONNECTED_TO (Cell ↔ Cell, neighbor)     │
  │  - DEPENDS_ON (uplink transmission)         │
  │  - ALARM_PROPAGATION (inferred from         │
  │    temporal patterns in alarm data)         │
  └─────────────────────────────────────────────┘

Root Cause Inference Graph:
  ┌─────────────────────────────────────────────┐
  │  Derived from KG + alarm data:              │
  │                                             │
  │  alarm_A at cell_X                          │
  │       │                                     │
  │       ↓ (30s delay, 0.87 correlation)       │
  │  alarm_B at cell_Y                          │
  │       │                                     │
  │       ↓ (45s delay, 0.91 correlation)       │
  │  alarm_C at cell_Z                          │
  │                                             │
  │  Root cause inference: cell_X is origin     │
  │  (all paths in inference graph lead to X)   │
  └─────────────────────────────────────────────┘
```

---

### 6.3 Auto-RCA: The Self-Improving Loop

The most distinctive feature of TN-AutoRCA is its ability to improve its own diagnostic code:

```
┌─────────────────────────────────────────────────────────────┐
│                    INITIAL CODE SOLUTION                     │
│                                                             │
│  def diagnose(kg: KnowledgeGraph, alarms: List[Alarm]):     │
│      # Step 1: Find alarm clusters by temporal proximity    │
│      # Step 2: Traverse KG to find common ancestors        │
│      # Step 3: Score ancestors by alarm count + severity    │
│      # Step 4: Return top-scoring node as root cause        │
└─────────────────────────────┬───────────────────────────────┘
                              │ Run on validation set
                              ▼
              ┌───────────────────────────┐
              │  CASES WHERE CODE FAILS   │
              │  (predicted ≠ ground      │
              │   truth, 3+ examples)     │
              └──────────────┬────────────┘
                             │
              ┌──────────────▼────────────┐
              │  LLM ANALYZES FAILURES    │
              │                           │
              │  "In all 3 failing cases, │
              │   the predicted node was  │
              │   the direct alarm origin │
              │   but the true root cause │
              │   was 2 hops upstream.    │
              │   The code should traverse│
              │   2 levels up the         │
              │   dependency chain."      │
              └──────────────┬────────────┘
                             │
              ┌──────────────▼────────────┐
              │  CODE REFINEMENT          │
              │                           │
              │  LLM generates improved   │
              │  version:                 │
              │  # Now traverse UP TO     │
              │  # 2 hops upstream        │
              │  ancestors = kg.bfs(      │
              │      start=alarm_node,    │
              │      max_depth=2,         │
              │      direction="upstream" │
              │  )                        │
              └──────────────┬────────────┘
                             │ Re-evaluate
                             ▼
              ┌───────────────────────────┐
              │  IMPROVED ACCURACY?       │
              │  Yes → commit new code    │
              │  No  → try different fix  │
              └───────────────────────────┘
```

This self-improvement loop runs offline (not during inference) and gradually makes the diagnostic code more accurate without retraining any model weights.

---

### 6.4 The Multi-Label Challenge

Unlike cloud RCA (binary: is this the root cause?) telecom RCA often has multiple simultaneous root causes, each triggering different alarm subsets. The paper frames this as:

> _"Telecommunication network alarm-based RCA is fundamentally a multi-label classification problem over complex, graph-structured data."_

The benchmark scenarios include cases where two independent faults (e.g., a transmission link failure AND an antenna hardware fault) cause overlapping alarm sets. Single-root-cause approaches systematically fail these cases.

This directly maps to the multi-answer scenarios in the 5G drive-test dataset.

---

### 6.5 Applicability to 5G Drive-Test RCA

**Highest applicability of all architectures for the 5G domain.** Specific mappings:

- The Knowledge Graph construction directly applies to the 5-table 5G data. Each cell is a node; neighbor relations, handover links, and interference links are edges.
- The graph traversal for root cause inference maps to the graph queries in the hybrid architecture (e.g., "FIND non-serving cells with high A2 threshold" is a typed graph query).
- The self-improving code loop can be applied to the decision tree classifier: when the tree fails, the LLM analyzes the failure pattern and suggests a threshold adjustment.
- The multi-label framing is critical for the `multiple-answer` tag scenarios.

---

## 7. GNN + Transformer for 5G RAN RCA

**Full Title:** _Root Cause Analysis of Anomalies in 5G RAN Using Graph Neural Network and Transformer_  
**arXiv:** 2406.15638 (2024)  
**Significance:** Pure ML approach — no LLM — capturing spatial fault propagation

---

### 7.1 Core Problem: Spatial-Temporal Fault Propagation

This paper addresses a phenomenon specific to wireless networks: **faults are not isolated to a single base station.** A power reduction at cell A forces neighboring cells to extend their coverage, causing their UEs to operate at worse SINR, elevating their BLER, and degrading their throughput. The _observed_ symptoms are at cells B, C, D — but the _root cause_ is at cell A.

Traditional per-cell RCA methods fail this scenario because they examine each cell in isolation. You need a model that understands the graph of interactions.

---

### 7.2 Architecture

```
┌──────────────────────────────────────────────────────┐
│           KPI TIME-SERIES PER CELL (input)            │
│  Cell 1: [RSRP_t1, SINR_t1, BLER_t1, PRB_t1, ...]   │
│  Cell 2: [RSRP_t1, SINR_t1, BLER_t1, PRB_t1, ...]   │
│  ...                                                  │
└──────────────────────────┬───────────────────────────┘
                           │
          ┌────────────────▼──────────────────┐
          │    NETWORK GRAPH CONSTRUCTION      │
          │                                    │
          │  Nodes = cells                     │
          │  Edges = neighbor relations        │
          │    (weighted by physical distance) │
          └────────────────┬──────────────────┘
                           │
          ┌────────────────▼──────────────────┐
          │    GRAPH NEURAL NETWORK (GNN)      │
          │                                    │
          │  Message passing:                  │
          │  Each cell's embedding aggregates  │
          │  signals from its neighbors.       │
          │                                    │
          │  After K rounds of message         │
          │  passing, each cell's embedding    │
          │  contains information about its    │
          │  K-hop neighborhood.               │
          │                                    │
          │  This captures fault propagation:  │
          │  cell A's power problem is visible │
          │  in the embeddings of cells B,C,D  │
          └────────────────┬──────────────────┘
                           │ Spatial embeddings
          ┌────────────────▼──────────────────┐
          │    TRANSFORMER (temporal)          │
          │                                    │
          │  Applies attention over time       │
          │  to capture when the fault began   │
          │  and how it evolved.               │
          │                                    │
          │  Self-attention identifies which   │
          │  time steps are most anomalous     │
          │  and how anomaly patterns relate   │
          │  across time.                      │
          └────────────────┬──────────────────┘
                           │ Spatio-temporal embeddings
          ┌────────────────▼──────────────────┐
          │    CLASSIFICATION HEAD             │
          │                                    │
          │  Multi-label classifier:           │
          │  - Which cells have faults?        │
          │  - What type of fault?             │
          │  - Simultaneous faults supported   │
          └───────────────────────────────────┘
```

---

### 7.3 Why GNN for RAN RCA

The paper's key observation: _"Failures are not isolated phenomena — a base station suffering from transmission power reduction will have reduced coverage, forcing neighboring base stations to extend their coverage."_

GNN message passing is the natural formalism for this:

- In each round, cell B receives information from cell A (its neighbor)
- If cell A has abnormally low RSRP (indicating power reduction), this signal propagates to B's embedding
- After 2–3 rounds, B's embedding reflects both its own KPIs and the anomalous state of its neighborhood
- The classifier can then learn that "B's KPIs are degraded AND its neighbor A has low RSRP → root cause is at A"

---

### 7.4 Limitations

- **Requires labeled training data:** The GNN must be trained on historical fault examples. For a new network or a new fault type, the model has no generalization capability without retraining.
- **Black-box:** There is no natural-language explanation of why the GNN made a decision — critical for engineer trust and SRE workflow integration.
- **Static graph assumption:** The model uses a fixed neighbor graph. If the physical network changes (new cell added, antenna reoriented), the model must be retrained.

---

### 7.5 Applicability to 5G Drive-Test RCA

**Best used as a feature extractor, not a standalone classifier.** The GNN can compute rich spatial embeddings of each cell's state (incorporating neighbor context), which are then fed as additional features to the fault family classifier in Layer 3. This gives the classifier spatial awareness without requiring it to re-derive neighborhood relationships from raw tables.

---

## 8. O-RAN Edge Agentic AI

**Full Title:** _Edge Agentic AI Framework for Autonomous Network Optimisation in O-RAN_  
**arXiv:** 2507.21696 (2025)

---

### 8.1 Architecture Context: O-RAN Timescales

O-RAN (Open Radio Access Network) disaggregates the traditional base station into three components — O-RU (Radio Unit), O-DU (Distributed Unit), O-CU (Central Unit) — and introduces two intelligent controllers:

| Controller  | Timescale | Applications                                        |
| ----------- | --------- | --------------------------------------------------- |
| Near-RT RIC | 10ms – 1s | xApps: scheduler parameter tuning, beam management  |
| Non-RT RIC  | > 1s      | rApps: policy optimization, RCA, long-term planning |

RCA operates at the Non-RT RIC level (seconds to minutes), while the consequences of RCA decisions (e.g., power adjustment) take effect at the Near-RT RIC level.

---

### 8.2 The Key Finding: LLM Agents Alone Are Insufficient

The paper's most important result: _"The edge framework achieves zero network outages under high-stress conditions, compared to 8.4% for traditional fixed-power networks and 3.3% for LLM agent-based approaches."_

This 3.3% vs 0% gap tells a crucial story: **LLM-only agents, despite being much better than fixed rules, still fail in a meaningful fraction of high-stress scenarios.** The edge framework's advantage comes from combining:

1. **Multimodal data fusion** (KPIs + traffic prediction + external context)
2. **Near-real-time responsiveness** (edge inference, not cloud round-trip)
3. **Hybrid ML + rule-based control** (ML for prediction, rules for safety constraints)

---

### 8.3 Architecture

```
┌────────────────────────────────────────────────────────────┐
│                 O-RAN NETWORK DATA STREAMS                  │
│  KPIs (10ms granularity), UE measurements, traffic load    │
└─────────────────────────────┬──────────────────────────────┘
                              │
          ┌───────────────────▼──────────────────┐
          │      MULTIMODAL DATA FUSION           │
          │                                       │
          │  - Network KPIs (time-series)         │
          │  - Traffic prediction model output    │
          │  - External context (time of day,     │
          │    events, weather if relevant)       │
          │  → Unified feature representation    │
          └───────────────────┬──────────────────┘
                              │
          ┌───────────────────▼──────────────────┐
          │      EDGE AGENT (Non-RT RIC)          │
          │                                       │
          │  Reasoning over fused features        │
          │  to determine:                        │
          │  1. Is there an anomaly?              │
          │  2. What is the likely cause?         │
          │  3. What parameter change fixes it?   │
          │  4. What are the side effects?        │
          └───────────────────┬──────────────────┘
                              │ Decision
          ┌───────────────────▼──────────────────┐
          │   SAFETY CONSTRAINT CHECKER           │
          │                                       │
          │  Validates proposed action:           │
          │  - Power within regulatory limits?    │
          │  - Tilt change within vendor limits?  │
          │  - Will this cause coverage hole?     │
          │  PASS → send to Near-RT RIC           │
          │  FAIL → generate alternative action  │
          └───────────────────┬──────────────────┘
                              │
          ┌───────────────────▼──────────────────┐
          │   Near-RT RIC (xApp execution)        │
          │                                       │
          │  Executes approved parameter change   │
          │  at sub-second timescale              │
          └───────────────────────────────────────┘
```

---

### 8.4 Applicability to 5G Drive-Test RCA

The O-RAN edge framework establishes the architectural context in which the hybrid RCA agent would eventually operate in production. The drive-test RCA agent operates at the Non-RT RIC level — it receives drive-test data (which is inherently offline) and generates recommendations for network engineers. The edge agent validates whether those recommendations are safe to execute and passes them to the Near-RT RIC for implementation.

**Key lesson:** The RCA agent's output is not the final step — it feeds into a safety constraint checker before any action is taken. This justifies the verifier layer in the hybrid architecture.

---

## 9. Agentic AI for RAN Management

**Full Title:** _Agentic AI for Mobile Network RAN Management and Optimization_  
**Authors:** Pellejero et al. (Universidad Politécnica de Madrid)  
**arXiv:** 2511.02532 (2025)

---

### 9.1 Conceptual Contribution

This paper is more of a **framework and taxonomy** than a specific system. Its contribution is defining the design patterns that characterize effective agentic AI systems for RAN management, providing a vocabulary for discussing and comparing approaches.

---

### 9.2 The Four Core Design Patterns

```
┌──────────────────────────────────────────────────────────┐
│                    AGENTIC AI PATTERNS                    │
├──────────────────────────────────────────────────────────┤
│                                                          │
│  1. REFLECTION                                           │
│     Agent evaluates its own outputs before               │
│     committing to them.                                  │
│     "I said the root cause is ping-pong, but             │
│      let me verify: is BLER actually low enough          │
│      to rule out RF degradation?"                        │
│                                                          │
│  2. PLANNING                                             │
│     Agent decomposes complex goals into                  │
│     sub-goals before executing.                          │
│     "To diagnose this, I need to:                        │
│      (a) classify fault family                           │
│      (b) identify target cell                            │
│      (c) score all candidates                            │
│      (d) apply tie-break if needed"                      │
│                                                          │
│  3. TOOL USE                                             │
│     Agent augments its reasoning with                    │
│     external tool calls (data retrieval,                 │
│     computation, API calls).                             │
│     "I'll call compute_ping_pong(signaling_df)           │
│      rather than parsing the events myself"              │
│                                                          │
│  4. MULTI-AGENT COLLABORATION                            │
│     Specialized sub-agents handle different              │
│     aspects of the problem; a coordinator                │
│     synthesizes their outputs.                           │
│     "RF specialist: SINR is 1.4 dB                       │
│      HO specialist: 3 ping-pong cycles                   │
│      Config specialist: A3 offset = 1 dB                │
│      → Coordinator: increase A3 offset"                 │
│                                                          │
└──────────────────────────────────────────────────────────┘
```

---

### 9.3 The Case Study: KPI-Based Autonomous RAN Decision-Making

The paper includes a practical case study where a time-series analytics agent collaborates with an LLM agent for KPI-based optimization:

```
Time-series agent:
  Input: Historical KPI stream (throughput, RSRP, SINR per cell)
  Output: Anomaly flags + statistical summaries
  Model: Lightweight ML model (runs on RIC hardware)

LLM agent:
  Input: Anomaly flags + summaries from time-series agent
  Output: Natural language diagnosis + recommended parameter changes
  Model: Full LLM (runs on cloud or powerful edge server)
```

This division of labor — fast ML for anomaly detection, slow LLM for diagnosis — is the same architecture used in the hybrid 5G RCA design.

---

### 9.4 Applicability to 5G Drive-Test RCA

The design patterns provide a checklist for evaluating the hybrid architecture:

- **Reflection:** Implemented via the verifier agent (Layer 7)
- **Planning:** Implemented via the SOP compiler (Layer 5)
- **Tool use:** Implemented via code-based feature extraction (Layer 1)
- **Multi-agent collaboration:** Implemented via the fault family specialist scorers (Layer 4) and multi-trajectory consensus (Layer 6)

---

## 10. SpecRCA

**Full Title:** _SpecRCA: Speculative Root Cause Analysis for Microservices via Hypothesize-Then-Verify_  
**Venue:** 2025 (preprint)

---

### 10.1 Core Innovation: Hypothesize-Then-Verify

SpecRCA introduces a paradigm shift from the standard "gather evidence → conclude" approach to a speculative "guess first → verify fast" approach, inspired by speculative execution in CPU design.

```
Standard RCA:
  Gather evidence → analyze → conclude → verify
  (sequential, slow to reach conclusion)

SpecRCA:
  ┌─────────────────────────────────────────┐
  │  HYPOTHESIS DRAFTING MODULE (fast)      │
  │                                         │
  │  Given incident description:            │
  │  "Checkout service latency spike"       │
  │                                         │
  │  Generate K hypotheses in parallel:    │
  │  H1: "Database connection pool         │
  │        exhausted" (prob: 0.4)          │
  │  H2: "Downstream payment service       │
  │        timeout" (prob: 0.3)            │
  │  H3: "JVM GC pause on app server"      │
  │        (prob: 0.2)                     │
  │  H4: "Network packet loss to DB"       │
  │        (prob: 0.1)                     │
  └─────────────────────────────────────────┘
                    │ (all 4 in parallel)
  ┌─────────────────▼───────────────────────┐
  │  PARALLEL ROOT CAUSE VERIFIER           │
  │                                         │
  │  For each hypothesis, find the          │
  │  minimum evidence that confirms         │
  │  or refutes it:                         │
  │                                         │
  │  H1 verify: check connection_pool metric│
  │  H2 verify: check payment service logs │
  │  H3 verify: check GC pause duration    │
  │  H4 verify: check network packet loss  │
  │                                         │
  │  Results (100ms):                       │
  │  H1: CONFIRMED (pool = 98%)            │
  │  H2: REFUTED (payment service healthy) │
  │  H3: REFUTED (no GC pauses)            │
  │  H4: REFUTED (network healthy)         │
  └─────────────────────────────────────────┘
                    │
  Final answer: H1 confirmed → connection pool issue
```

---

### 10.2 Performance Characteristics

SpecRCA achieves superior accuracy AND speed compared to sequential approaches because:

- The hypothesis generator is a lightweight LLM call (just generate candidate causes, no tool calls)
- The verifiers are narrow single-question tool calls, not full investigations
- Parallelism means the total time is max(verification_times), not sum(verification_times)

---

### 10.3 Applicability to 5G Drive-Test RCA

The hypothesize-then-verify pattern maps directly to the hybrid architecture's Layer 3 + Layer 4:

- **Hypothesis drafting** = fault family classifier generating a ranked list of candidate families
- **Parallel verifier** = family-specific scorers running in parallel against the candidate options
- The "minimum evidence" principle maps to the scoring rules: each family scorer only checks the specific KPI signals relevant to that family, not the full evidence card

This is already the design — but naming it explicitly as "speculative" makes the architecture intent clearer and justifies the parallelization investment.

---

## 11. TAMO

**Full Title:** _TAMO: Fine-Grained Root Cause Analysis via Tool-Assisted LLM Agent with Multi-Modality Observation Data in Cloud-Native Systems_  
**arXiv:** 2504.20462 (2025)

---

### 11.1 The Multi-Modality Problem

TAMO specifically addresses the **modality alignment problem**: when an LLM receives data from multiple modalities (numerical metrics, textual logs, graph traces), it cannot natively reason across them because the modalities exist in different semantic spaces. A metric value of "923ms" and a log entry "connection timeout after 1000ms retry" are both evidence of the same problem — but an LLM without proper modality alignment treats them as unrelated text.

---

### 11.2 Architecture

```
┌─────────────────────────────────────────────────────────┐
│             MULTI-MODALITY INPUT                         │
│  Metrics: numerical time-series                          │
│  Logs: semi-structured text                              │
│  Traces: graph-structured dependency data                │
└────────────────────┬────────────────────────────────────┘
                     │
     ┌───────────────▼──────────────────┐
     │    MODALITY-SPECIFIC ENCODERS    │
     │                                  │
     │  Metric encoder:                 │
     │    Statistical features +        │
     │    anomaly score → embedding     │
     │                                  │
     │  Log encoder:                    │
     │    Template extraction +         │
     │    semantic parsing → embedding  │
     │                                  │
     │  Trace encoder:                  │
     │    Graph attention network →     │
     │    service dependency embedding  │
     └───────────────┬──────────────────┘
                     │ Aligned embeddings
     ┌───────────────▼──────────────────┐
     │    UNIFIED SEMANTIC SPACE        │
     │                                  │
     │  All modalities projected to     │
     │  same embedding space using      │
     │  contrastive alignment:          │
     │  "923ms metric" and "timeout     │
     │  log" have similar embeddings    │
     │  because they co-occur in        │
     │  training incidents.             │
     └───────────────┬──────────────────┘
                     │ Unified representation
     ┌───────────────▼──────────────────┐
     │    TOOL-ASSISTED LLM AGENT       │
     │                                  │
     │  Receives unified representation │
     │  + original telemetry access     │
     │  via tools for follow-up queries │
     └───────────────┬──────────────────┘
                     │
     ┌───────────────▼──────────────────┐
     │         ROOT CAUSE OUTPUT        │
     └──────────────────────────────────┘
```

---

### 11.3 Applicability to 5G Drive-Test RCA

The modality alignment problem exists in 5G data but is less severe than in cloud systems. The five data sources (user-plane, config, signaling, traffic, MR) are all tabular — they do not include free-form logs or graph traces. The feature extraction layer (Layer 1) already handles the alignment by computing typed scalar features from all sources into a single `EvidenceCard`. TAMO's alignment approach would be most valuable if the system were extended to handle raw vendor log files or packet captures.

---

## 12. Cloud Atlas

**Full Title:** _Cloud Atlas: Efficient Fault Localization for Cloud Systems using Language Models and Causal Insight_  
**Venue:** 2024 (preprint)

---

### 12.1 The Causal Insight Innovation

Cloud Atlas introduces **causal graph reasoning** as the primary mechanism for fault localization. Rather than correlating metrics (which can find spurious correlations) or following alert rules (which are brittle), Cloud Atlas constructs a causal DAG (Directed Acyclic Graph) representing how events causally influence each other, then uses the graph to localize the fault.

```
Standard correlation-based approach:
  "CPU usage and latency are both elevated → maybe CPU is the cause"
  (but correlation ≠ causation; both could be caused by traffic spike)

Causal graph approach:
  traffic_spike → CPU_overload → GC_pressure → high_latency
                                ↓
                              OOM_kill → pod_restart → availability_drop

  If traffic_spike is observed, ALL downstream nodes are expected to be elevated.
  The root cause is the upstream node not explained by its own parents.
```

---

### 12.2 Applicability to 5G Drive-Test RCA

Causal reasoning is implicit in the 5G RCA fault families. For example:

```
Inter-freq threshold too high → A2/A5 triggers late → UE stays on weak serving cell
                              → SINR low → BLER high → throughput degraded
```

Making this causal chain explicit as a DAG, and checking whether the observed evidence is consistent with each causal path, would make the fault family classifier more robust. This is a future enhancement for the hybrid architecture, not a core component for the current version.

---

## 13. Resolve AI

**Full Title:** _Resolve AI: Continuous SRE Agent for Modern Software Incidents_  
**Website:** resolve.ai

---

### 13.1 Production SRE Agent Architecture

Resolve AI represents the commercial implementation of academic RCA research. Its architecture emphasizes **continuous operation** rather than reactive incident response:

```
PRE-INCIDENT (continuous monitoring):
  - Topology-aware correlation: maintain current service dependency graphs
  - Proactive anomaly detection: flag degradation before it becomes an incident
  - Knowledge base building: index past incidents, runbooks, postmortems

DURING INCIDENT (real-time assistance):
  - From first alert: automated initial investigation
  - Evidence aggregation: logs, metrics, traces, deployment events in one view
  - Hypothesis generation: candidate root causes with confidence scores
  - Escalation path: recommend correct team based on blast radius analysis

POST-INCIDENT (knowledge capture):
  - Automated postmortem drafting
  - Root cause tagging for future pattern matching
  - SOP update suggestions based on what worked
```

---

### 13.2 The Topology-Awareness Principle

Resolve AI's documentation notes: _"Topology-aware correlation requires service and data dependency graphs to remain current."_ This is a critical operational requirement often missed in research systems: **static graphs go stale.** A service that consumed 5 downstream dependencies last week may consume 8 today after a deployment. RCA reasoning over a stale graph produces wrong results.

For 5G drive-test RCA, this maps to keeping the neighbor relation tables current — network reconfigurations change which cells are configured neighbors of which, and a stale config table would cause the `best_neighbor_configured` check to fail silently.

---

### 13.3 Applicability to 5G Drive-Test RCA

Resolve AI provides the operational model for how the 5G RCA agent would function at scale:

- Continuously ingest new drive-test batches as they arrive
- Maintain a running knowledge base of fault patterns and their effective remedies
- Generate remediation tickets automatically for confirmed high-confidence diagnoses
- Flag low-confidence diagnoses for human expert review with pre-computed evidence

---

## 14. Synthesis: How Each Architecture Maps to the Hybrid Design

The hybrid 5G RCA agent is not any one of these architectures — it is a **deliberate composition** of the specific innovations from each:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                    HYBRID 5G RCA AGENT LAYER MAPPING                        │
├──────────┬──────────────────────────────────────────┬─────────────────────┐
│  Layer   │  What It Does                             │  Source Architecture │
├──────────┼──────────────────────────────────────────┼─────────────────────┤
│  0       │  Statistical pre-filter (symmetric ratio) │  MicroRCA-Agent     │
│  1       │  Code-based feature extraction            │  OpenRCA / RCAgent  │
│  2       │  Knowledge graph construction             │  TN-AutoRCA         │
│          │  + spatial embeddings                     │  + GNN+Transformer  │
│  3       │  Deterministic fault family classifier    │  Flow-of-Action     │
│          │  (SOP-driven decision tree)               │  (SOP trigger rules)│
│  4       │  Parallel family-specific scorers         │  mABC (specialists) │
│          │  + speculative candidate verification     │  + SpecRCA          │
│  5       │  SOP-guided LLM reasoning                 │  Flow-of-Action     │
│  6       │  Multi-trajectory consensus voting        │  RCAgent            │
│  7       │  Narrow contradiction verifier            │  OpenRCA            │
│  12      │  Deterministic tie-breaking               │  (original design)  │
│  Ops     │  Continuous monitoring + knowledge update │  Resolve AI         │
│  Latency │  Adaptive depth under time pressure       │  O-RAN Edge Agent   │
│  Improve │  Self-improving code via error analysis   │  TN-AutoRCA         │
└──────────┴──────────────────────────────────────────┴─────────────────────┘
```

---

## 15. Comparative Analysis Table

| Architecture    | Domain           | Primary Innovation                   | LLM Role               | Latency Profile        | Accuracy (Own Benchmark)         | 5G Drive-Test Fit |
| --------------- | ---------------- | ------------------------------------ | ---------------------- | ---------------------- | -------------------------------- | ----------------- |
| OpenRCA         | Cloud SW         | Code-as-context-manager              | Query planner          | Fast (single call)     | 11.34% baseline (hard benchmark) | ★★★★☆             |
| RCAgent         | Cloud SW         | Self-Consistency over trajectories   | Primary reasoner       | Slow (K × ReAct)       | Significantly > ReAct            | ★★★☆☆             |
| Flow-of-Action  | Cloud SW         | SOP-guided constrained reasoning     | SOP executor           | Medium                 | 64.01%                           | ★★★★★             |
| mABC            | Microservices    | Decentralized multi-agent voting     | 7 specialists          | Slow (7 parallel)      | Best on AIOps benchmark          | ★★★★☆             |
| MicroRCA-Agent  | Microservices    | Statistical pre-filter + 2-stage     | Summarizer + localizer | Fast                   | Competition-winning              | ★★★★☆             |
| TN-AutoRCA      | **Telecom**      | Knowledge graph + self-improvement   | Graph reasoner         | Medium                 | F1 > 70%                         | ★★★★★             |
| GNN+Transformer | **5G RAN**       | Spatial fault propagation            | None (pure ML)         | Fast (inference)       | High (own dataset)               | ★★★★☆             |
| O-RAN Edge AI   | **5G RAN**       | Hybrid ML + LLM + safety constraints | Decision maker         | Near-RT                | 0% outage rate                   | ★★★☆☆             |
| Agentic AI RAN  | **5G RAN**       | Design pattern taxonomy              | All roles              | Variable               | N/A (framework)                  | ★★★☆☆             |
| SpecRCA         | Microservices    | Hypothesize-then-verify parallel     | Hypothesis generator   | Fast (parallel verify) | Better than sequential           | ★★★☆☆             |
| TAMO            | Cloud-native     | Modality alignment for multi-modal   | Aligned reasoner       | Medium                 | Better than single-modal         | ★★☆☆☆             |
| Cloud Atlas     | Cloud SW         | Causal graph reasoning               | Causal reasoner        | Medium                 | Better than correlation          | ★★☆☆☆             |
| Resolve AI      | Any (commercial) | Continuous topology-aware SRE        | Full SRE agent         | Continuous             | Production (unreported)          | ★★★☆☆             |

---

## 16. References

1. **OpenRCA: Can Large Language Models Locate the Root Cause of Software Failures?**  
   Xu, Junjielong et al. ICLR 2025. Microsoft Research Asia + Tsinghua University.  
   https://github.com/microsoft/OpenRCA  
   https://netman.aiops.org/wp-content/uploads/2025/05/13411_OpenRCA_Can_Large_Langua.pdf

2. **RCAgent: Cloud Root Cause Analysis by Autonomous Agents with Tool-Augmented Large Language Models**  
   Wang, Zefan et al. CIKM 2024. Alibaba Cloud, DAMO Academy.  
   https://arxiv.org/abs/2310.16340  
   https://dl.acm.org/doi/10.1145/3627673.3680016

3. **Flow-of-Action: SOP Enhanced LLM-Based Multi-Agent System for Root Cause Analysis**  
   Pei, Changhua et al. WWW Companion 2025.  
   https://arxiv.org/abs/2502.08224

4. **mABC: Multi-Agent Blockchain-Inspired Collaboration for Root Cause Analysis in Micro-Services Architecture**  
   Zhang et al. EMNLP 2024 (Findings).  
   https://arxiv.org/abs/2404.12135

5. **MicroRCA-Agent: Microservice Root Cause Analysis Method Based on Large Language Model Agents**  
   AIOps Challenge 2025. arXiv:2509.15635  
   https://arxiv.org/pdf/2509.15635

6. **TN-AutoRCA: Benchmark Construction and Agentic Framework for Self-Improving Alarm-Based Root Cause Analysis in Telecommunication Networks**  
   arXiv:2507.18190 (2025).  
   https://arxiv.org/pdf/2507.18190

7. **Root Cause Analysis of Anomalies in 5G RAN Using Graph Neural Network and Transformer**  
   arXiv:2406.15638 (2024).  
   https://arxiv.org/pdf/2406.15638

8. **Edge Agentic AI Framework for Autonomous Network Optimisation in O-RAN**  
   arXiv:2507.21696 (2025).  
   https://arxiv.org/pdf/2507.21696

9. **Agentic AI for Mobile Network RAN Management and Optimization**  
   Pellejero, Jorge et al. Universidad Politécnica de Madrid. arXiv:2511.02532 (2025).  
   https://arxiv.org/pdf/2511.02532

10. **Leveraging Multi-Agent Framework for Root Cause Analysis**  
    Complex & Intelligent Systems, Springer. November 2025.  
    https://link.springer.com/article/10.1007/s40747-025-02096-0

11. **TAMO: Fine-Grained Root Cause Analysis via Tool-Assisted LLM Agent with Multi-Modality Observation Data**  
    arXiv:2504.20462 (2025).  
    https://arxiv.org/html/2504.20462

12. **Cloud Atlas: Efficient Fault Localization for Cloud Systems using Language Models and Causal Insight**  
    arXiv preprint, 2024.

13. **The Future of Root Cause Analysis (RCA) in Software Engineering**  
    Resolve AI. https://resolve.ai/glossary/what-is-root-cause-analysis

14. **Leveraging AI Agents for Autonomous Networks: A Reference Architecture and Empirical Studies**  
    arXiv:2509.08312 (2025). https://arxiv.org/pdf/2509.08312

15. **Agentic AI for Intent-Driven Optimization in Cell-Free O-RAN**  
    arXiv:2602.22539 (2025). https://arxiv.org/pdf/2602.22539

---

_Document version: 1.0 | Scope: Comprehensive RCA Architecture Survey for 5G Drive-Test Domain | May 2026_
