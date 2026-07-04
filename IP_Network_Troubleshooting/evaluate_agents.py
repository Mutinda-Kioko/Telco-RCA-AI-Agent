#!/usr/bin/env python3
"""Evaluate independent IP_Network_Troubleshooting agents.

Exact accuracy is only reported when labels are present. Public IP_Network_Troubleshooting
test.json files do not contain labels, so those runs report answer coverage and
format validity instead.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
TRACK_B_ROOT = Path(__file__).resolve().parent
DEFAULT_AGENTS = [
    TRACK_B_ROOT / "agents" / "topology_agent",
    TRACK_B_ROOT / "agents" / "path_graph_agent",
    TRACK_B_ROOT / "agents" / "hybrid_agent",
    TRACK_B_ROOT / "agents" / "casebook_agent",
]


@dataclass
class EvalItem:
    scenario_id: str
    question_id: str
    question: str
    raw: dict[str, Any]
    ground_truth: str | None = None


def normalize_answer(text: str | None) -> str:
    if text is None:
        return ""
    lines = [line.strip() for line in str(text).replace("\\n", "\n").splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines)


def load_agent(agent_dir: Path):
    agent_file = agent_dir / "agent.py"
    if not agent_file.exists():
        raise FileNotFoundError(f"Missing agent.py in {agent_dir}")
    module_name = f"trackb_agent_{agent_dir.name}"
    spec = importlib.util.spec_from_file_location(module_name, agent_file)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {agent_file}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    if not hasattr(module, "solve"):
        raise AttributeError(f"{agent_file} must define solve(item, repo_root, phase)")
    return module


def load_test_json(path: Path, labels: dict[str, str] | None = None) -> list[EvalItem]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items: list[EvalItem] = []
    labels = labels or {}
    for item in data:
        task = item.get("task", {})
        scenario_id = str(item.get("scenario_id", ""))
        qid = str(task.get("id", ""))
        gt = (
            item.get("ground_truth")
            or item.get("answer")
            or task.get("ground_truth")
            or task.get("answer")
            or labels.get(scenario_id)
            or labels.get(qid)
        )
        items.append(
            EvalItem(
                scenario_id=scenario_id,
                question_id=qid,
                question=str(task.get("question", "")),
                raw=item,
                ground_truth=normalize_answer(gt) if gt else None,
            )
        )
    return items


def load_examples(path: Path) -> list[EvalItem]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items: list[EvalItem] = []
    for idx, item in enumerate(data, 1):
        items.append(
            EvalItem(
                scenario_id=f"example-{idx}",
                question_id=str(idx),
                question=str(item.get("question", "")),
                raw=item,
                ground_truth=normalize_answer(item.get("ground_truth")),
            )
        )
    return items


def load_labels(path: Path | None) -> dict[str, str]:
    if not path:
        return {}
    labels: dict[str, str] = {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = row.get("scenario_id") or row.get("ID") or row.get("id") or row.get("question_id")
            ans = row.get("answer") or row.get("ground_truth") or row.get("IP_Network_Troubleshooting") or row.get("prediction")
            if key and ans:
                labels[str(key)] = normalize_answer(ans)
    return labels


def infer_format_family(question: str) -> str:
    q = question.lower()
    if "fault" in q or "unreachable" in q or "failed" in q or "interruption" in q or "alarm" in q:
        return "fault"
    if "physical outbound" in q or "physical inbound" in q or "l2 forwarding" in q:
        return "physical_path"
    if "planning data" in q or "restore the link" in q or "supplement the link" in q or "topology links" in q:
        return "topology"
    if "->" in q or "path from" in q or "service path" in q or "addressing" in q:
        return "path"
    return "unknown"


def format_valid(question: str, answer: str) -> bool:
    answer = normalize_answer(answer)
    if not answer:
        return False
    family = infer_format_family(question)
    lines = answer.splitlines()
    if family == "fault":
        return all(len(line.split(";")) == 3 and all(part for part in line.split(";")) for line in lines)
    if family == "topology":
        pat = re.compile(r"^[A-Za-z0-9_.-]+\([A-Za-z0-9/_.():-]+\)->[A-Za-z0-9_.-]+\([A-Za-z0-9/_.():-]+\)$")
        return all(bool(pat.match(line)) for line in lines)
    if family in {"path", "physical_path"}:
        return all("->" in line and not re.search(r"\s", line) for line in lines)
    return bool(answer.strip())


def run_agent(agent_dir: Path, items: list[EvalItem], phase: int, limit: int | None) -> dict[str, Any]:
    module = load_agent(agent_dir)
    rows = []
    correct = 0
    labeled = 0
    answered = 0
    valid = 0
    selected_items = items[:limit] if limit else items

    for item in selected_items:
        try:
            pred = module.solve(item.raw, repo_root=REPO_ROOT, phase=phase)
        except Exception as exc:  # Keep eval robust; trace exact exception.
            pred = ""
            error = f"{type(exc).__name__}: {exc}"
        else:
            error = None
        pred_norm = normalize_answer(pred)
        gt_norm = normalize_answer(item.ground_truth)
        is_answered = bool(pred_norm)
        is_valid = format_valid(item.question, pred_norm)
        is_correct = None
        if item.ground_truth is not None:
            labeled += 1
            is_correct = pred_norm == gt_norm
            if is_correct:
                correct += 1
        if is_answered:
            answered += 1
        if is_valid:
            valid += 1
        rows.append(
            {
                "scenario_id": item.scenario_id,
                "question_id": item.question_id,
                "prediction": pred_norm,
                "ground_truth": gt_norm if item.ground_truth is not None else None,
                "correct": is_correct,
                "format_valid": is_valid,
                "error": error,
            }
        )

    total = len(selected_items)
    return {
        "agent": agent_dir.name,
        "total": total,
        "labeled": labeled,
        "exact_accuracy": (correct / labeled) if labeled else None,
        "correct": correct if labeled else None,
        "answered": answered,
        "answer_coverage": answered / total if total else 0.0,
        "format_valid": valid,
        "format_valid_rate": valid / total if total else 0.0,
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate IP_Network_Troubleshooting independent agents")
    parser.add_argument("--dataset", type=Path, default=None, help="IP_Network_Troubleshooting test.json path")
    parser.add_argument("--labels", type=Path, default=None, help="Optional labels CSV")
    parser.add_argument("--examples", action="store_true", help="Evaluate IP_Network_Troubleshooting/examples/traces.json")
    parser.add_argument("--phase", type=int, default=1)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--agents", nargs="*", type=Path, default=DEFAULT_AGENTS)
    parser.add_argument("--out-dir", type=Path, default=TRACK_B_ROOT / "agent_eval_results")
    args = parser.parse_args()

    if args.examples:
        items = load_examples(TRACK_B_ROOT / "examples" / "traces.json")
        dataset_name = "examples"
    elif args.dataset:
        items = load_test_json(args.dataset, labels=load_labels(args.labels))
        dataset_name = f"phase{args.phase}_{args.dataset.stem}"
    else:
        parser.error("Use --examples or --dataset")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    all_summaries = []
    for agent_dir in args.agents:
        summary = run_agent(agent_dir.resolve(), items, args.phase, args.limit)
        all_summaries.append({k: v for k, v in summary.items() if k != "rows"})
        detail_path = args.out_dir / f"{dataset_name}_{agent_dir.name}_detail.json"
        detail_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        csv_path = args.out_dir / f"{dataset_name}_{agent_dir.name}_predictions.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["scenario_id", "question_id", "prediction", "ground_truth", "correct", "format_valid", "error"],
            )
            writer.writeheader()
            writer.writerows(summary["rows"])

    report = {
        "dataset": dataset_name,
        "phase": args.phase,
        "generated_at": datetime.now().isoformat(),
        "note": "exact_accuracy is null when no labels/ground_truth are available",
        "summaries": all_summaries,
    }
    report_path = args.out_dir / f"{dataset_name}_summary.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
