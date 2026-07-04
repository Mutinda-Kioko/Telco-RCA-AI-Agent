#!/usr/bin/env python3
"""Build a IP_Network_Troubleshooting submission CSV from an official sample file.

The official submission format contains both Wireless_Troubleshooting and IP_Network_Troubleshooting columns. This
script preserves every sample value except IP_Network_Troubleshooting cells whose IDs have local
IP_Network_Troubleshooting predictions.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path


def read_predictions(path: Path) -> dict[str, str]:
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no CSV header")

        id_field = "scenario_id" if "scenario_id" in reader.fieldnames else "ID"
        prediction_field = "prediction" if "prediction" in reader.fieldnames else "IP_Network_Troubleshooting"
        if id_field not in reader.fieldnames or prediction_field not in reader.fieldnames:
            raise ValueError(
                f"{path} must contain scenario_id/prediction or ID/IP_Network_Troubleshooting columns"
            )

        predictions: dict[str, str] = {}
        for row in reader:
            scenario_id = (row.get(id_field) or "").strip()
            prediction = (row.get(prediction_field) or "").strip()
            if scenario_id and prediction:
                predictions[scenario_id] = prediction

    if not predictions:
        raise ValueError(f"{path} did not contain any non-empty predictions")
    return predictions


def build_submission(sample_path: Path, predictions_path: Path, output_path: Path) -> None:
    predictions = read_predictions(predictions_path)

    with sample_path.open(newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["ID", "Wireless_Troubleshooting", "IP_Network_Troubleshooting"]:
            raise ValueError(
                f"{sample_path} header must be exactly ID,Wireless_Troubleshooting,IP_Network_Troubleshooting; "
                f"got {reader.fieldnames}"
            )
        rows = list(reader)

    updated_ids: set[str] = set()
    for row in rows:
        scenario_id = row["ID"].strip()
        if scenario_id in predictions:
            row["IP_Network_Troubleshooting"] = predictions[scenario_id]
            updated_ids.add(scenario_id)

    missing_from_sample = sorted(set(predictions) - updated_ids)
    if missing_from_sample:
        preview = ", ".join(missing_from_sample[:5])
        raise ValueError(
            f"{len(missing_from_sample)} prediction IDs were not in the sample: {preview}"
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["ID", "Wireless_Troubleshooting", "IP_Network_Troubleshooting"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {output_path}")
    print(f"Rows: {len(rows)}")
    print(f"IP_Network_Troubleshooting rows updated: {len(updated_ids)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    build_submission(args.sample, args.predictions, args.out)


if __name__ == "__main__":
    main()
