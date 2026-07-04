#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Track 1 / Wireless_Troubleshooting RCA agent.

The original starter file used a generic iterative tool-calling loop.  This
version is a Wireless_Troubleshooting-specific RCA runner:

1. Load scenarios from the challenge JSON file.
2. Read telemetry directly from local JSON when present, or from the Wireless_Troubleshooting
   tool server/cloud API when the JSON contains API placeholders.
3. Extract wireless RCA features from user-plane, configuration, KPI, MR, and
   signaling data.
4. Score the provided answer options using deterministic telco rules.
5. Optionally ask one configured Qwen/OpenAI-compatible model to adjudicate
   close cases.
6. Write result.csv in the exact Wireless_Troubleshooting format: ID,Answer.

Only one model endpoint is supported.  There is no model router, fallback model,
subagent path, or multi-agent voting.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import os
import re
import ssl
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd

try:
    import requests
except Exception:  # pragma: no cover - urllib fallback keeps local smoke tests dependency-light.
    requests = None

try:
    import httpx
    from openai import APIConnectionError, APIError, APITimeoutError, OpenAI, RateLimitError
except Exception:  # pragma: no cover - handled at runtime for heuristic-only use.
    httpx = None
    OpenAI = None
    RateLimitError = APIConnectionError = APITimeoutError = APIError = Exception

try:
    from urllib3.exceptions import InsecureRequestWarning

    if requests is not None:
        requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
except Exception:
    pass

from logger import init_logger


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_PHASE2_INPUT = SCRIPT_DIR / "data" / "Phase_2" / "test.json"
DEFAULT_PHASE1_INPUT = SCRIPT_DIR / "data" / "Phase_1" / "test.json"
DEFAULT_TRAIN_INPUT = SCRIPT_DIR / "data" / "Phase_1" / "train.json"
DEFAULT_INPUT = DEFAULT_PHASE2_INPUT if DEFAULT_PHASE2_INPUT.exists() else DEFAULT_PHASE1_INPUT


# -----------------------------------------------------------------------------
# Constants
# -----------------------------------------------------------------------------

PLACEHOLDER_MARKERS = (
    "please use the api",
    "to be determined",
    "use the cloud server",
)

TELEMETRY_FIELDS = (
    "network_configuration_data",
    "user_plane_data",
    "traffic_data",
    "mr_data",
    "signaling_plane_data",
)

ENDPOINTS = {
    "config": "/config-data",
    "user": "/user-plane-data",
    "traffic": "/get_kpi_data",
    "mr": "/get_mr_data",
    "signaling": "/signaling-plane-event-log",
    "health": "/health",
}

ALL_FAMILY_GROUPS = (
    "add_neighbor",
    "adjust_azimuth",
    "check_server",
    "decrease_a3",
    "decrease_covinterfreq",
    "decrease_power",
    "increase_a3",
    "increase_power",
    "insufficient_data",
    "lift_tilt",
    "modify_pdcch",
    "press_down_tilt",
)

RCA_SYSTEM_PROMPT = """You are a senior 5G wireless RCA adjudicator for Wireless_Troubleshooting.

Task:
- Select the best answer option IDs for the degraded-throughput scenario.
- Use only the provided option IDs.
- Respect the required answer count range exactly.
- Analyze internally, but return only compact JSON. Do not reveal chain-of-thought.

Decision discipline:
1. First identify the fault family from the evidence card.
2. Then choose the candidate target cell(s) whose role and counters match that family.
3. Prefer evidence-backed candidates over generic high scores.
4. If the heuristic score and target evidence disagree, trust the target evidence.
5. Never invent an option ID or a cell not present in the candidate list.
6. Compare at least two plausible fault families internally and reject any option
   whose target lacks direct telemetry support.

Return JSON only:
{"answer_ids":["C1"],"selected":["C1"],"validated_claims":["short evidence fact"],"rejected":[{"id":"C2","why":"short reason"}],"confidence":0.0,"reason":"one concise evidence-backed sentence"}"""

RCA_DECISION_RUBRIC = {
    "modify_pdcch": "Use when serving-cell CCE failure is high or serving-cell DL CCE allocation success is very low; target the serving cell.",
    "check_server": "Use when RF is good, RB allocation is high, grants are very low, and CCE health is normal.",
    "lift_tilt": "Use for high PRB pressure with low UE RBs when the UE is inside the beam; target a non-serving top neighbor with high downtilt/spare load.",
    "insufficient_data": "Use when very high PRB/low RB looks like capacity or no specific antenna/server remedy is supported.",
    "add_neighbor": "Use when RRC re-establishment or unconfigured stronger neighbor indicates missing neighbor relation; pair serving with measured strongest neighbor.",
    "decrease_a3": "Use when stronger configured intra-frequency neighbor indicates sticky handover; target the serving cell with high A3 offset.",
    "decrease_power_press_down": "Use for overlap/interference: low SINR, high BLER, one-shot A2/A3, target high-power low-downtilt interfering neighbor.",
    "increase_a3": "Use for ping-pong: repeated A2/A3 handovers, low BLER, low MCS, target low-A3 cells.",
    "decrease_covinterfreq": "Use for A2/A5 inter-frequency coverage threshold issue; target low-height/low-downtilt cells with A2/A5 thresholds around -95, not serving or strongest measured neighbor.",
}


# -----------------------------------------------------------------------------
# Data models
# -----------------------------------------------------------------------------


@dataclass
class OptionCandidate:
    option_id: str
    label: str
    family: str
    family_group: str
    target_keys: List[str] = field(default_factory=list)
    source_key: Optional[str] = None
    target_key: Optional[str] = None
    delta: Optional[float] = None
    desired_symbols: Optional[int] = None
    score: float = 0.0
    reasons: List[str] = field(default_factory=list)


@dataclass
class EvidenceBundle:
    source: str
    raw_config: str = ""
    raw_user: str = ""
    raw_traffic: str = ""
    raw_mr: str = ""
    raw_signaling: str = ""
    config_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    user_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    traffic_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    mr_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    signaling_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    errors: List[str] = field(default_factory=list)
    api_calls: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class WirelessFeatures:
    scenario_id: str
    question_type: str
    expected_min_answers: int
    expected_max_answers: int
    has_local_or_api_data: bool = False
    evidence_source: str = "none"
    bad_time: Optional[str] = None
    serving_pci: Optional[int] = None
    serving_key: Optional[str] = None
    serving_arfcn: Optional[float] = None
    serving_rsrp: Optional[float] = None
    serving_sinr: Optional[float] = None
    throughput: Optional[float] = None
    median_throughput: Optional[float] = None
    max_throughput: Optional[float] = None
    rb_count: Optional[float] = None
    cce_fail_rate: Optional[float] = None
    avg_mcs: Optional[float] = None
    grant: Optional[float] = None
    initial_bler: Optional[float] = None
    residual_bler: Optional[float] = None
    speed_kmh: Optional[float] = None
    best_neighbor_pci: Optional[int] = None
    best_neighbor_key: Optional[str] = None
    best_neighbor_rsrp: Optional[float] = None
    best_neighbor_delta: Optional[float] = None
    mr_best_neighbor_pci: Optional[int] = None
    mr_best_neighbor_key: Optional[str] = None
    mr_best_neighbor_delta: Optional[float] = None
    configured_neighbor_pcis: List[int] = field(default_factory=list)
    configured_neighbor_keys: List[str] = field(default_factory=list)
    best_neighbor_configured: Optional[bool] = None
    top_neighbor_keys: List[str] = field(default_factory=list)
    neighbor_measurements: List[Dict[str, Any]] = field(default_factory=list)
    dl_prb_utilization: Optional[float] = None
    ul_prb_interference: Optional[float] = None
    dl_cce_utilization: Optional[float] = None
    dl_cce_success_rate: Optional[float] = None
    weak_coverage_ratio: Optional[float] = None
    horizontal_angle: Optional[float] = None
    tilt_angle: Optional[float] = None
    serving_distance_m: Optional[float] = None
    handover_event_count: int = 0
    failure_event_count: int = 0
    a2_event_count: int = 0
    a3_event_count: int = 0
    a5_event_count: int = 0
    handover_attempt_count: int = 0
    rrc_reestablish_count: int = 0
    signaling_event_counts: Dict[str, int] = field(default_factory=dict)
    missing_reasons: List[str] = field(default_factory=list)
    cell_features: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    family_scores: Dict[str, float] = field(default_factory=dict)
    family_reasons: Dict[str, List[str]] = field(default_factory=dict)
    desired_family_sequence: List[str] = field(default_factory=list)


@dataclass
class ScenarioResult:
    scenario_id: str
    answer: str
    heuristic_answer: str
    model_answer: str
    status: str
    latency_seconds: float
    evidence_source: str
    api_call_count: int
    model_used: bool
    score: Optional[float]
    reason: str


class LlmCallBudget:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self.lock = threading.Lock()

    def reserve(self) -> bool:
        with self.lock:
            if self.used >= self.limit:
                return False
            self.used += 1
            return True


# -----------------------------------------------------------------------------
# Generic helpers
# -----------------------------------------------------------------------------


def resolve_path(path_value: str | Path) -> Path:
    path = Path(path_value).expanduser()
    if path.is_absolute():
        return path
    return (Path.cwd() / path).resolve()


def load_json(path: Path) -> List[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"Expected a list of scenarios in {path}")
    return data


def safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if isinstance(value, str):
        value = value.strip()
        if not value or value == "-":
            return None
        value = value.replace("%", "")
    try:
        return float(value)
    except Exception:
        return None


def safe_int(value: Any) -> Optional[int]:
    number = safe_float(value)
    if number is None:
        return None
    try:
        return int(round(number))
    except Exception:
        return None


def numeric_series(df: pd.DataFrame, column: str) -> pd.Series:
    if df.empty or column not in df.columns:
        return pd.Series(dtype="float64")
    return pd.to_numeric(df[column], errors="coerce")


def nanmean(df: pd.DataFrame, column: str) -> Optional[float]:
    series = numeric_series(df, column)
    if series.empty:
        return None
    value = series.mean(skipna=True)
    return None if pd.isna(value) else float(value)


def pipe_df(raw: Any) -> pd.DataFrame:
    if not isinstance(raw, str):
        return pd.DataFrame()
    text = raw.strip()
    if not text or "|" not in text:
        return pd.DataFrame()
    try:
        return pd.read_csv(io.StringIO(text), sep="|")
    except Exception:
        return pd.DataFrame()


def is_real_telemetry(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    text = raw.strip()
    if not text or "|" not in text:
        return False
    lowered = text.lower()
    return not any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def scenario_has_real_local_data(scenario: Dict[str, Any]) -> bool:
    data = scenario.get("data", {}) or {}
    return any(is_real_telemetry(data.get(field)) for field in TELEMETRY_FIELDS)


def option_sort_key(option_id: str) -> Tuple[int, str]:
    match = re.search(r"\d+", str(option_id))
    return (int(match.group()) if match else 10_000, str(option_id))


def normalize_answer_ids(option_ids: Iterable[str]) -> str:
    seen = set()
    normalized: List[str] = []
    for option_id in option_ids:
        option_id = str(option_id).strip().upper()
        if not option_id:
            continue
        if re.fullmatch(r"\d+", option_id):
            option_id = f"C{option_id}"
        if not re.fullmatch(r"C\d+", option_id):
            continue
        if option_id not in seen:
            seen.add(option_id)
            normalized.append(option_id)
    normalized.sort(key=option_sort_key)
    return "|".join(normalized)


def split_answer(answer: str) -> List[str]:
    return [x.strip().upper() for x in str(answer or "").split("|") if x.strip()]


def answer_iou(prediction: str, truth: str) -> Optional[float]:
    if not truth or str(truth).lower() == "to be determined":
        return None
    pred_set = set(split_answer(prediction))
    truth_set = set(split_answer(truth))
    if not pred_set and not truth_set:
        return 1.0
    if not pred_set or not truth_set:
        return 0.0
    return len(pred_set & truth_set) / len(pred_set | truth_set)


def bounded(value: Optional[float], default: float = 0.0) -> float:
    return default if value is None else float(value)


def add_score(scores: Dict[str, float], reasons: Dict[str, List[str]], family: str, amount: float, reason: str) -> None:
    scores[family] = scores.get(family, 0.0) + amount
    reasons.setdefault(family, []).append(f"{amount:+.2f}: {reason}")


def safe_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): safe_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [safe_json(v) for v in value]
    if isinstance(value, tuple):
        return [safe_json(v) for v in value]
    if isinstance(value, pd.DataFrame):
        return f"<DataFrame rows={len(value)} cols={len(value.columns)}>"
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
    return value


def cell_key_from_row(row: pd.Series) -> Optional[str]:
    gnodeb = safe_int(row.get("gNodeB ID"))
    cell = safe_int(row.get("Cell ID"))
    if gnodeb is None or cell is None:
        return None
    return f"{gnodeb}_{cell}"


def key_to_tuple(key: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    if not key:
        return (None, None)
    match = re.fullmatch(r"(\d+)_(\d+)", key)
    if not match:
        return (None, None)
    return (int(match.group(1)), int(match.group(2)))


def calculate_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    delta_lon = math.radians(lon2 - lon1)
    x = math.sin(delta_lon) * math.cos(lat2_rad)
    y = math.cos(lat1_rad) * math.sin(lat2_rad) - math.sin(lat1_rad) * math.cos(lat2_rad) * math.cos(delta_lon)
    bearing = math.degrees(math.atan2(x, y))
    return (bearing + 360) % 360


def horizontal_angle(user_lon: float, user_lat: float, cell_lon: float, cell_lat: float, azimuth: float) -> float:
    bearing = calculate_bearing(cell_lat, cell_lon, user_lat, user_lon)
    diff = abs(bearing - azimuth) % 360
    return 360 - diff if diff > 180 else diff


def haversine_distance_m(point_lon: float, point_lat: float, cell_lon: float, cell_lat: float) -> float:
    radius_km = 6371.0
    lat1 = math.radians(point_lat)
    lon1 = math.radians(point_lon)
    lat2 = math.radians(cell_lat)
    lon2 = math.radians(cell_lon)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return radius_km * 2 * math.asin(math.sqrt(a)) * 1000


def vertical_tilt_angle(user_lon: float, user_lat: float, cell_lon: float, cell_lat: float, height: float, downtilt: float) -> float:
    distance_m = haversine_distance_m(user_lon, user_lat, cell_lon, cell_lat)
    height_diff = -height
    if distance_m == 0:
        tilt = math.copysign(90, height_diff)
    else:
        tilt = math.degrees(math.atan2(height_diff, distance_m))
    return tilt - downtilt


def load_env_files() -> None:
    """Load simple KEY=VALUE pairs from repo/Wireless_Troubleshooting .env files without an extra dependency."""
    for path in (SCRIPT_DIR.parent / ".env", SCRIPT_DIR / ".env"):
        if not path.exists():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def parse_neighbor_list(raw_value: Any, key_by_pci: Dict[int, str]) -> Tuple[List[int], List[str]]:
    text = str(raw_value or "")
    pcis: List[int] = []
    keys: List[str] = []
    for item in re.findall(r"(\d+)_(\d+)_(\d+)", text):
        gnodeb, _arfcn, pci_text = item
        pci = safe_int(pci_text)
        if pci is None:
            continue
        pcis.append(pci)
        key = key_by_pci.get(pci)
        if key:
            keys.append(key)
        else:
            # Keep a best-effort gNodeB-scoped key for provenance even when the
            # neighbor cell is not present in the local config table.
            keys.append(f"{gnodeb}_?")
    return pcis, keys


# -----------------------------------------------------------------------------
# Data provider
# -----------------------------------------------------------------------------


class Track1DataProvider:
    def __init__(
        self,
        server_url: str,
        api_token: Optional[str],
        use_local_data: str,
        timeout: float,
        max_retries: int,
        logger: logging.Logger,
        verify_ssl: bool = False,
    ):
        self.server_url = server_url.rstrip("/")
        self.api_token = api_token
        self.use_local_data = use_local_data
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.logger = logger
        self.verify_ssl = verify_ssl
        self.session = requests.Session() if requests is not None else None

    def _headers(self, scenario_id: str) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "X-Scenario-Id": scenario_id}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
            headers["X-API-Token"] = self.api_token
        return headers

    def _api_get(self, endpoint_key: str, scenario_id: str, params: Optional[Dict[str, Any]] = None) -> Tuple[Any, Dict[str, Any]]:
        endpoint = ENDPOINTS[endpoint_key]
        url = f"{self.server_url}{endpoint}"
        event = {
            "endpoint": endpoint,
            "params": params or {},
            "ok": False,
            "latency_seconds": None,
            "error": None,
            "attempts": 0,
        }
        for attempt in range(self.max_retries + 1):
            started = time.time()
            event["attempts"] = attempt + 1
            try:
                if self.session is not None:
                    resp = self.session.get(
                        url,
                        params=params or {},
                        headers=self._headers(scenario_id),
                        timeout=self.timeout,
                        verify=self.verify_ssl,
                    )
                    event["latency_seconds"] = round(time.time() - started, 3)
                    if resp.status_code >= 400:
                        body = resp.text[:300]
                        event["error"] = f"HTTP {resp.status_code}: {body}"
                        if self._should_retry_http(resp.status_code, attempt):
                            self._sleep_before_retry(attempt)
                            continue
                        return "", event
                    event["ok"] = True
                    try:
                        return resp.json(), event
                    except Exception:
                        return resp.text, event

                query = urlencode(params or {})
                full_url = f"{url}?{query}" if query else url
                context = None if self.verify_ssl else ssl._create_unverified_context()
                request = Request(full_url, headers=self._headers(scenario_id), method="GET")
                with urlopen(request, timeout=self.timeout, context=context) as resp:
                    body = resp.read().decode("utf-8")
                    event["latency_seconds"] = round(time.time() - started, 3)
                    event["ok"] = 200 <= resp.status < 300
                    if not event["ok"]:
                        event["error"] = f"HTTP {resp.status}: {body[:300]}"
                        if self._should_retry_http(resp.status, attempt):
                            self._sleep_before_retry(attempt)
                            continue
                        return "", event
                    try:
                        return json.loads(body), event
                    except Exception:
                        return body, event
            except Exception as exc:
                event["latency_seconds"] = round(time.time() - started, 3)
                event["error"] = str(exc)
                if attempt < self.max_retries:
                    self._sleep_before_retry(attempt)
                    continue
                return "", event
        return "", event

    def _should_retry_http(self, status_code: int, attempt: int) -> bool:
        if attempt >= self.max_retries:
            return False
        return status_code == 429 or 500 <= status_code < 600

    @staticmethod
    def _sleep_before_retry(attempt: int) -> None:
        time.sleep(min(0.25 * (2**attempt), 2.0))

    @staticmethod
    def _extract_raw(payload: Any, key_candidates: Sequence[str]) -> str:
        if isinstance(payload, str):
            return payload
        if isinstance(payload, dict):
            for key in key_candidates:
                value = payload.get(key)
                if isinstance(value, str):
                    return value
            for value in payload.values():
                if isinstance(value, str) and "|" in value:
                    return value
        return ""

    def _local_evidence(self, scenario: Dict[str, Any]) -> EvidenceBundle:
        data = scenario.get("data", {}) or {}
        evidence = EvidenceBundle(
            source="local",
            raw_config=data.get("network_configuration_data") or "",
            raw_user=data.get("user_plane_data") or "",
            raw_traffic=data.get("traffic_data") or "",
            raw_mr=data.get("mr_data") or "",
            raw_signaling=data.get("signaling_plane_data") or "",
        )
        self._parse_evidence(evidence)
        return evidence

    def _api_evidence(self, scenario: Dict[str, Any]) -> EvidenceBundle:
        scenario_id = scenario.get("scenario_id", "")
        evidence = EvidenceBundle(source="api")

        for endpoint_key, raw_attr, keys in (
            ("config", "raw_config", ("Network Configuration Data", "network_configuration_data")),
            ("user", "raw_user", ("User Plane Data", "user_plane_data")),
            ("traffic", "raw_traffic", ("Traffic Data", "traffic_data")),
            ("mr", "raw_mr", ("MR Data", "mr_data")),
        ):
            payload, event = self._api_get(endpoint_key, scenario_id)
            evidence.api_calls.append(event)
            if event["ok"]:
                setattr(evidence, raw_attr, self._extract_raw(payload, keys))
            else:
                evidence.errors.append(f"{ENDPOINTS[endpoint_key]}: {event['error']}")

        self._parse_evidence(evidence)

        bad_time = self._infer_bad_time(evidence.user_df)
        if bad_time:
            payload, event = self._api_get("signaling", scenario_id, params={"time": bad_time})
            evidence.api_calls.append(event)
            if event["ok"]:
                evidence.raw_signaling = self._extract_raw(payload, ("Signaling Plane Data", "signaling_plane_data"))
                if not evidence.raw_signaling and isinstance(payload, str):
                    evidence.raw_signaling = payload
                evidence.signaling_df = pipe_df(evidence.raw_signaling)
            else:
                evidence.errors.append(f"{ENDPOINTS['signaling']}: {event['error']}")

        return evidence

    @staticmethod
    def _infer_bad_time(user_df: pd.DataFrame) -> Optional[str]:
        if user_df.empty or "Timestamp" not in user_df.columns:
            return None
        throughput_col = "5G KPI PCell Layer2 MAC DL Throughput [Mbps]"
        if throughput_col not in user_df.columns:
            return str(user_df.iloc[-1]["Timestamp"])
        throughput = numeric_series(user_df, throughput_col)
        if throughput.empty or throughput.dropna().empty:
            return str(user_df.iloc[-1]["Timestamp"])
        idx = throughput.idxmin()
        return str(user_df.loc[idx, "Timestamp"])

    @staticmethod
    def _parse_evidence(evidence: EvidenceBundle) -> None:
        evidence.config_df = pipe_df(evidence.raw_config)
        evidence.user_df = pipe_df(evidence.raw_user)
        evidence.traffic_df = pipe_df(evidence.raw_traffic)
        evidence.mr_df = pipe_df(evidence.raw_mr)
        evidence.signaling_df = pipe_df(evidence.raw_signaling)

    def load(self, scenario: Dict[str, Any]) -> EvidenceBundle:
        local_available = scenario_has_real_local_data(scenario)
        if self.use_local_data == "always":
            evidence = self._local_evidence(scenario)
            if not local_available:
                evidence.errors.append("Forced local-data mode, but scenario telemetry is missing or placeholder text.")
            return evidence
        if self.use_local_data == "auto" and local_available:
            return self._local_evidence(scenario)
        return self._api_evidence(scenario)


# -----------------------------------------------------------------------------
# Option parsing
# -----------------------------------------------------------------------------


class OptionParser:
    def parse_options(self, scenario: Dict[str, Any]) -> List[OptionCandidate]:
        options = scenario.get("task", {}).get("options", []) or []
        return [self.parse_option(item.get("id", ""), item.get("label", "")) for item in options]

    def parse_option(self, option_id: str, label: str) -> OptionCandidate:
        family, group = self._family(label)
        target_keys = re.findall(r"\d+_\d+", label)
        source_key = target_keys[0] if target_keys else None
        target_key = target_keys[-1] if target_keys else None
        delta = self._parse_delta(label)
        desired_symbols = self._parse_desired_symbols(label)
        return OptionCandidate(
            option_id=str(option_id).strip().upper(),
            label=label,
            family=family,
            family_group=group,
            target_keys=target_keys,
            source_key=source_key,
            target_key=target_key,
            delta=delta,
            desired_symbols=desired_symbols,
        )

    @staticmethod
    def _family(label: str) -> Tuple[str, str]:
        text = label.lower()
        if "insufficient" in text:
            return "insufficient_data", "insufficient_data"
        if "check test server" in text or "transmission issues" in text:
            return "check_server", "check_server"
        if "add neighbor" in text:
            return "add_neighbor", "add_neighbor"
        if "azimuth" in text:
            return "adjust_azimuth", "adjust_azimuth"
        if "press down" in text and "tilt" in text:
            return "press_down_tilt", "press_down_tilt"
        if "lift" in text and "tilt" in text:
            return "lift_tilt", "lift_tilt"
        if "increase transmission power" in text:
            return "increase_power", "increase_power"
        if "decrease transmission power" in text:
            return "decrease_power", "decrease_power"
        if "decrease a3" in text:
            return "decrease_a3", "decrease_a3"
        if "increase a3" in text:
            return "increase_a3", "increase_a3"
        if "covinterfreq" in text:
            if "a2rsrpthld" in text and "a5rsrpthld1" not in text:
                return "decrease_covinterfreq_a2", "decrease_covinterfreq"
            if "a5rsrpthld1" in text and "a2rsrpthld" not in text:
                return "decrease_covinterfreq_a5_1", "decrease_covinterfreq"
            return "decrease_covinterfreq", "decrease_covinterfreq"
        if "pdcch" in text:
            return "modify_pdcch", "modify_pdcch"
        return "unknown", "unknown"

    @staticmethod
    def _parse_delta(label: str) -> Optional[float]:
        match = re.search(r"by\s+(-?\d+(?:\.\d+)?)", label, flags=re.IGNORECASE)
        if match:
            return safe_float(match.group(1))
        return None

    @staticmethod
    def _parse_desired_symbols(label: str) -> Optional[int]:
        match = re.search(r"to\s+(\d+)\s*SYM", label, flags=re.IGNORECASE)
        if match:
            return safe_int(match.group(1))
        return None


# -----------------------------------------------------------------------------
# Feature extraction
# -----------------------------------------------------------------------------


class WirelessFeatureExtractor:
    throughput_col = "5G KPI PCell Layer2 MAC DL Throughput [Mbps]"
    serving_pci_col = "5G KPI PCell RF Serving PCI"
    serving_arfcn_col = "5G KPI PCell RF Serving ARFCN"
    serving_rsrp_col = "5G KPI PCell RF Serving SS-RSRP [dBm]"
    serving_sinr_col = "5G KPI PCell RF Serving SS-SINR [dB]"
    rb_col = "5G KPI PCell Layer1 DL RB Num (Including 0)"

    def extract(self, scenario: Dict[str, Any], evidence: EvidenceBundle) -> WirelessFeatures:
        scenario_id = scenario.get("scenario_id", "")
        question_type, min_answers, max_answers = self._question_answer_range(scenario)
        features = WirelessFeatures(
            scenario_id=scenario_id,
            question_type=question_type,
            expected_min_answers=min_answers,
            expected_max_answers=max_answers,
            evidence_source=evidence.source,
        )

        if evidence.config_df.empty:
            features.missing_reasons.append("network configuration data is missing")
        if evidence.user_df.empty:
            features.missing_reasons.append("user-plane data is missing")

        features.has_local_or_api_data = not evidence.config_df.empty and not evidence.user_df.empty
        if not features.has_local_or_api_data:
            features.family_scores, features.family_reasons = self._family_scores(features)
            features.desired_family_sequence = self._desired_family_sequence(features)
            return features

        config_df = self._normalize_config(evidence.config_df)
        user_df = evidence.user_df.copy()
        traffic_df = evidence.traffic_df.copy()
        mr_df = evidence.mr_df.copy()
        signaling_df = evidence.signaling_df.copy()
        cell_by_key, key_by_pci = self._cell_maps(config_df)
        features.cell_features = cell_by_key

        bad_row = self._bad_user_row(user_df)
        if bad_row is None:
            features.missing_reasons.append("unable to locate poor-throughput user-plane sample")
            features.family_scores, features.family_reasons = self._family_scores(features)
            features.desired_family_sequence = self._desired_family_sequence(features)
            return features

        features.bad_time = str(bad_row.get("Timestamp")) if "Timestamp" in bad_row.index else None
        features.throughput = safe_float(bad_row.get(self.throughput_col))
        throughput_series = numeric_series(user_df, self.throughput_col)
        if not throughput_series.empty:
            features.median_throughput = safe_float(throughput_series.median(skipna=True))
            features.max_throughput = safe_float(throughput_series.max(skipna=True))

        features.serving_pci = safe_int(bad_row.get(self.serving_pci_col))
        features.serving_key = key_by_pci.get(features.serving_pci)
        features.serving_arfcn = safe_float(bad_row.get(self.serving_arfcn_col))
        features.serving_rsrp = safe_float(bad_row.get(self.serving_rsrp_col))
        features.serving_sinr = safe_float(bad_row.get(self.serving_sinr_col))
        features.rb_count = safe_float(bad_row.get(self.rb_col))
        features.cce_fail_rate = safe_float(bad_row.get("CCE Fail Rate"))
        features.avg_mcs = safe_float(bad_row.get("Avg MCS"))
        features.grant = safe_float(bad_row.get("Grant"))
        features.initial_bler = safe_float(bad_row.get("Initial BLER(%)"))
        features.residual_bler = safe_float(bad_row.get("Residual BLER(%)"))
        features.speed_kmh = safe_float(bad_row.get("GPS Speed (km/h)"))

        self._extract_configured_neighbors(features, config_df, key_by_pci)
        self._extract_neighbor_features(features, bad_row, key_by_pci)
        self._extract_mr_features(features, mr_df, key_by_pci)
        self._extract_traffic_features(features, traffic_df)
        self._extract_geometry_features(features, bad_row)
        self._extract_signaling_features(features, signaling_df)

        features.family_scores, features.family_reasons = self._family_scores(features)
        features.desired_family_sequence = self._desired_family_sequence(features)
        return features

    @staticmethod
    def _question_answer_range(scenario: Dict[str, Any]) -> Tuple[str, int, int]:
        description = scenario.get("task", {}).get("description", "") or ""
        lowered = description.lower()
        if "two to four" in lowered or "several" in lowered or "multiple" in lowered:
            return ("multi", 2, 4)
        return ("single", 1, 1)

    @staticmethod
    def _normalize_config(config_df: pd.DataFrame) -> pd.DataFrame:
        df = config_df.copy()
        for column in df.columns:
            if column in {"PCell Neighbor Cell (gNodeBID_ARFCN_PCI)", "Duplex Mode", "Band", "TxRx Mode"}:
                continue
            converted = pd.to_numeric(df[column], errors="coerce")
            if converted.notna().any():
                df[column] = converted
        return df

    @staticmethod
    def _cell_maps(config_df: pd.DataFrame) -> Tuple[Dict[str, Dict[str, Any]], Dict[int, str]]:
        cell_by_key: Dict[str, Dict[str, Any]] = {}
        key_by_pci: Dict[int, str] = {}
        for _, row in config_df.iterrows():
            key = cell_key_from_row(row)
            if not key:
                continue
            row_dict = row.to_dict()
            row_dict["cell_key"] = key
            cell_by_key[key] = row_dict
            pci = safe_int(row.get("PCI"))
            if pci is not None:
                key_by_pci[pci] = key
        return cell_by_key, key_by_pci

    def _bad_user_row(self, user_df: pd.DataFrame) -> Optional[pd.Series]:
        if user_df.empty:
            return None
        if self.throughput_col not in user_df.columns:
            return user_df.iloc[-1]
        throughput = numeric_series(user_df, self.throughput_col)
        if throughput.empty or throughput.dropna().empty:
            return user_df.iloc[-1]
        return user_df.loc[throughput.idxmin()]

    def _extract_neighbor_features(
        self,
        features: WirelessFeatures,
        bad_row: pd.Series,
        key_by_pci: Dict[int, str],
    ) -> None:
        measurements: List[Dict[str, Any]] = []
        for rank in range(1, 6):
            pci_col = f"Measurement PCell Neighbor Cell Top Set(Cell Level) Top {rank} PCI"
            rsrp_col = f"Measurement PCell Neighbor Cell Top Set(Cell Level) Top {rank} Filtered Tx BRSRP [dBm]"
            pci = safe_int(bad_row.get(pci_col))
            rsrp = safe_float(bad_row.get(rsrp_col))
            if pci is None or rsrp is None:
                continue
            if features.serving_pci is not None and pci == features.serving_pci:
                continue
            key = key_by_pci.get(pci)
            delta = rsrp - features.serving_rsrp if features.serving_rsrp is not None else None
            measurements.append({"rank": rank, "pci": pci, "key": key, "rsrp": rsrp, "delta_to_serving": delta})

        measurements.sort(key=lambda item: item["rsrp"], reverse=True)
        features.neighbor_measurements = measurements
        features.top_neighbor_keys = [m["key"] for m in measurements if m.get("key")]

        if measurements:
            best = measurements[0]
            features.best_neighbor_pci = best.get("pci")
            features.best_neighbor_key = best.get("key")
            features.best_neighbor_rsrp = best.get("rsrp")
            features.best_neighbor_delta = best.get("delta_to_serving")
            if features.best_neighbor_pci is not None:
                features.best_neighbor_configured = features.best_neighbor_pci in set(features.configured_neighbor_pcis)

    def _extract_configured_neighbors(
        self,
        features: WirelessFeatures,
        config_df: pd.DataFrame,
        key_by_pci: Dict[int, str],
    ) -> None:
        if not features.serving_key or config_df.empty:
            return
        gnodeb, cell = key_to_tuple(features.serving_key)
        if gnodeb is None or cell is None:
            return
        mask = (pd.to_numeric(config_df.get("gNodeB ID"), errors="coerce") == gnodeb) & (
            pd.to_numeric(config_df.get("Cell ID"), errors="coerce") == cell
        )
        rows = config_df.loc[mask]
        if rows.empty:
            return
        pcis, keys = parse_neighbor_list(rows.iloc[0].get("PCell Neighbor Cell (gNodeBID_ARFCN_PCI)"), key_by_pci)
        features.configured_neighbor_pcis = pcis
        features.configured_neighbor_keys = keys

    def _extract_mr_features(
        self,
        features: WirelessFeatures,
        mr_df: pd.DataFrame,
        key_by_pci: Dict[int, str],
    ) -> None:
        if mr_df.empty or features.serving_pci is None:
            return
        serving_rows = mr_df[pd.to_numeric(mr_df.get("Serving PCI"), errors="coerce") == features.serving_pci]
        if serving_rows.empty:
            serving_rows = mr_df
        best: Optional[Dict[str, Any]] = None
        for _, row in serving_rows.iterrows():
            serving_rsrp = safe_float(row.get("Serving RSRP(dBm)"))
            for rank in range(1, 4):
                pci = safe_int(row.get(f"Neighbor {rank} PCI"))
                rsrp = safe_float(row.get(f"Neighbor {rank} RSRP(dBm)"))
                if pci is None or rsrp is None:
                    continue
                delta = rsrp - serving_rsrp if serving_rsrp is not None else None
                item = {"pci": pci, "key": key_by_pci.get(pci), "rsrp": rsrp, "delta": delta}
                if best is None or rsrp > best["rsrp"]:
                    best = item
        if best:
            features.mr_best_neighbor_pci = best.get("pci")
            features.mr_best_neighbor_key = best.get("key")
            features.mr_best_neighbor_delta = best.get("delta")

    def _extract_traffic_features(self, features: WirelessFeatures, traffic_df: pd.DataFrame) -> None:
        if traffic_df.empty:
            return
        for _, row in traffic_df.iterrows():
            gnodeb = safe_int(row.get("gNodeB_ID"))
            cell = safe_int(row.get("Cell_ID"))
            if gnodeb is None or cell is None:
                continue
            key = f"{gnodeb}_{cell}"
            if key not in features.cell_features:
                continue
            features.cell_features[key].update(
                {
                    "traffic_dl_prb_utilization": safe_float(row.get("Downlink PRB utilization(%)")),
                    "traffic_ul_prb_interference": safe_float(row.get("Uplink PRB Interference(dBm)")),
                    "traffic_user_dl_throughput": safe_float(row.get("User Downlink Throughput(Mbps)")),
                    "traffic_weak_coverage_ratio": safe_float(row.get("Downlink Weak Coversge Ratio")),
                    "traffic_dl_cce_success_rate": safe_float(row.get("Downlink CCE Allocation Success Rate(%)")),
                }
            )

        serving_rows = traffic_df
        gnodeb, cell = key_to_tuple(features.serving_key)
        if gnodeb is not None and cell is not None:
            if "gNodeB_ID" in traffic_df.columns and "Cell_ID" in traffic_df.columns:
                mask = (pd.to_numeric(traffic_df["gNodeB_ID"], errors="coerce") == gnodeb) & (
                    pd.to_numeric(traffic_df["Cell_ID"], errors="coerce") == cell
                )
                selected = traffic_df.loc[mask]
                if not selected.empty:
                    serving_rows = selected

        features.dl_prb_utilization = nanmean(serving_rows, "Downlink PRB utilization(%)")
        features.ul_prb_interference = nanmean(serving_rows, "Uplink PRB Interference(dBm)")
        features.dl_cce_utilization = nanmean(serving_rows, "Downlink CCE utilization(%)")
        features.dl_cce_success_rate = nanmean(serving_rows, "Downlink CCE Allocation Success Rate(%)")
        features.weak_coverage_ratio = nanmean(serving_rows, "Downlink Weak Coversge Ratio")

    def _extract_geometry_features(self, features: WirelessFeatures, bad_row: pd.Series) -> None:
        if not features.serving_key:
            return
        cell = features.cell_features.get(features.serving_key)
        if not cell:
            return
        user_lon = safe_float(bad_row.get("Longitude"))
        user_lat = safe_float(bad_row.get("Latitude"))
        cell_lon = safe_float(cell.get("Longitude"))
        cell_lat = safe_float(cell.get("Latitude"))
        azimuth = safe_float(cell.get("Mechanical Azimuth"))
        height = safe_float(cell.get("Height"))
        downtilt = safe_float(cell.get("Mechanical Downtilt"))
        if None in (user_lon, user_lat, cell_lon, cell_lat):
            return
        features.serving_distance_m = haversine_distance_m(user_lon, user_lat, cell_lon, cell_lat)
        if azimuth is not None:
            features.horizontal_angle = horizontal_angle(user_lon, user_lat, cell_lon, cell_lat, azimuth)
        if height is not None and downtilt is not None:
            features.tilt_angle = vertical_tilt_angle(user_lon, user_lat, cell_lon, cell_lat, height, downtilt)

    @staticmethod
    def _extract_signaling_features(features: WirelessFeatures, signaling_df: pd.DataFrame) -> None:
        if signaling_df.empty:
            return
        if "Event Name" in signaling_df.columns:
            counts = Counter(str(v) for v in signaling_df["Event Name"].dropna())
            features.signaling_event_counts = dict(counts)
            names = " ".join(counts.keys()).lower()
            features.a2_event_count = sum(count for name, count in counts.items() if "a2" in name.lower())
            features.a3_event_count = sum(count for name, count in counts.items() if "a3" in name.lower())
            features.a5_event_count = sum(count for name, count in counts.items() if "a5" in name.lower())
            features.handover_attempt_count = sum(count for name, count in counts.items() if "handoverattempt" in name.lower())
            features.rrc_reestablish_count = sum(count for name, count in counts.items() if "reestablish" in name.lower())
        else:
            names = ""
        text = " ".join(str(v) for v in signaling_df.astype(str).values.ravel()).lower()
        features.handover_event_count = len(re.findall(r"handover|a3|a5|a2", text))
        features.failure_event_count = len(re.findall(r"fail|failure|drop|timeout|reject", text))
        if names and not features.handover_event_count:
            features.handover_event_count = features.a2_event_count + features.a3_event_count + features.a5_event_count

    def _family_scores(self, features: WirelessFeatures) -> Tuple[Dict[str, float], Dict[str, List[str]]]:
        scores: Dict[str, float] = {family: 0.0 for family in ALL_FAMILY_GROUPS}
        reasons: Dict[str, List[str]] = {family: [] for family in ALL_FAMILY_GROUPS}

        if not features.has_local_or_api_data:
            add_score(scores, reasons, "insufficient_data", 9.0, "required telemetry is unavailable")
            return scores, reasons

        rsrp = features.serving_rsrp
        sinr = features.serving_sinr
        rb = features.rb_count
        cce_fail = features.cce_fail_rate
        mcs = features.avg_mcs
        grant = features.grant
        init_bler = features.initial_bler
        residual_bler = features.residual_bler
        best_delta = features.best_neighbor_delta
        mr_delta = features.mr_best_neighbor_delta
        effective_neighbor_delta = best_delta
        if effective_neighbor_delta is None or (mr_delta is not None and mr_delta > effective_neighbor_delta):
            effective_neighbor_delta = mr_delta
        neighbor_configured = features.best_neighbor_configured
        dl_prb = features.dl_prb_utilization
        dl_cce_success = features.dl_cce_success_rate
        weak_cov = features.weak_coverage_ratio
        horizontal = features.horizontal_angle
        tilt = features.tilt_angle

        # Baseline priors learned from the Phase 1 shape: avoid zero scores so
        # every option remains rankable even with partial evidence.
        for family in scores:
            add_score(scores, reasons, family, 0.05, "small baseline prior")

        if dl_prb is not None and dl_prb >= 65:
            looks_like_tilt_extension = (
                rb is not None
                and rb <= 125
                and bounded(sinr) >= 7
                and horizontal is not None
                and horizontal <= 50
                and tilt is not None
                and -6 <= tilt <= 0
            )
            if looks_like_tilt_extension:
                add_score(scores, reasons, "lift_tilt", 9.0, "high PRB pressure with low UE RB allocation and user inside main lobe supports tilt lift")
            else:
                add_score(scores, reasons, "insufficient_data", 7.0, "very high DL PRB utilization without clear antenna remedy points to capacity/insufficient local RCA")

        if cce_fail is not None and cce_fail >= 0.35:
            add_score(scores, reasons, "modify_pdcch", 7.5, "high CCE fail rate")
        if dl_cce_success is not None and dl_cce_success < 75:
            add_score(scores, reasons, "modify_pdcch", 4.0, "low DL CCE allocation success rate")
        if grant is not None and 500 <= grant < 750 and rb is not None and rb >= 220:
            add_score(scores, reasons, "modify_pdcch", 2.0, "low grant count with high RB allocation")

        if grant is not None and grant < 700 and rb is not None and rb >= 220 and bounded(sinr) >= 6.5 and bounded(cce_fail) < 0.25:
            add_score(scores, reasons, "check_server", 7.0, "good RF/RB conditions but very low grants suggest transmission/test-server issue")

        if rb is not None and rb <= 120 and bounded(sinr) >= 8 and bounded(dl_prb, 30.0) < 65:
            add_score(scores, reasons, "lift_tilt", 7.0, "low RB allocation with otherwise usable RF suggests coverage extension by lifting tilt")

        if rsrp is not None and rsrp <= -100 and bounded(sinr) < 4:
            add_score(scores, reasons, "adjust_azimuth", 6.0, "weak serving RSRP and low SINR indicate serving beam alignment issue")
            add_score(scores, reasons, "increase_power", 6.0, "weak serving RSRP indicates serving power may need increase")
            if weak_cov is not None and weak_cov >= 0.03:
                add_score(scores, reasons, "adjust_azimuth", 1.0, "weak coverage ratio reinforces antenna alignment issue")
                add_score(scores, reasons, "increase_power", 0.8, "weak coverage ratio reinforces coverage improvement action")

        if sinr is not None and sinr <= 0 and effective_neighbor_delta is not None and effective_neighbor_delta >= 7:
            if neighbor_configured is False:
                add_score(scores, reasons, "add_neighbor", 9.0, "stronger measured/MR neighbor is absent from configured neighbor list")
                add_score(scores, reasons, "decrease_a3", -1.0, "A3 tuning cannot help before neighbor relation exists")
            elif neighbor_configured is True:
                add_score(scores, reasons, "decrease_a3", 6.0, "stronger neighbor is already configured, so handover threshold tuning is plausible")
                add_score(scores, reasons, "add_neighbor", 2.0, "neighbor is strong, but it already appears configured")
            else:
                add_score(scores, reasons, "add_neighbor", 8.0, "neighbor is much stronger than serving cell during poor throughput")

        if sinr is not None and sinr <= 0.5 and effective_neighbor_delta is not None and 3.5 <= effective_neighbor_delta < 7.5:
            if neighbor_configured is False:
                add_score(scores, reasons, "add_neighbor", 5.5, "stronger neighbor is not configured")
                add_score(scores, reasons, "decrease_a3", 2.0, "moderately stronger neighbor could also indicate sticky A3 threshold")
            else:
                add_score(scores, reasons, "decrease_a3", 7.5, "neighbor is stronger and already configured, pointing to intra-frequency handover threshold")

        if features.rrc_reestablish_count > 0:
            add_score(scores, reasons, "add_neighbor", 12.0, "RRC reestablishment during A3 neighbor measurement strongly indicates neighbor-relation repair")
            add_score(scores, reasons, "decrease_a3", -6.0, "RRC reestablishment is a stronger neighbor-relation signal than simple A3 offset tuning")

        if sinr is not None and 0.5 <= sinr <= 6 and best_delta is not None and best_delta >= -0.5:
            add_score(scores, reasons, "decrease_power", 5.0, "low SINR with nearby neighbor suggests overlap/interference")
            add_score(scores, reasons, "press_down_tilt", 5.0, "low SINR with overlap suggests pressing down interfering tilt")
            if init_bler is not None and init_bler < 8 and bounded(mcs, 99) < 9:
                add_score(scores, reasons, "increase_a3", 5.0, "low MCS with low BLER suggests handover ping-pong should be made harder")
            elif init_bler is not None and init_bler >= 12:
                add_score(scores, reasons, "decrease_power", 1.0, "high initial BLER reinforces interference mitigation")
                add_score(scores, reasons, "press_down_tilt", 1.0, "high initial BLER reinforces overlap mitigation")

        if (
            sinr is not None
            and sinr <= 4
            and init_bler is not None
            and init_bler >= 15
            and features.a2_event_count <= 1
            and features.a3_event_count <= 1
            and features.rrc_reestablish_count == 0
        ):
            add_score(scores, reasons, "decrease_power", 7.0, "A2/A3 one-shot low-SINR high-BLER profile points to overlap power mitigation")
            add_score(scores, reasons, "press_down_tilt", 7.0, "A2/A3 one-shot low-SINR high-BLER profile points to overlap tilt mitigation")
            add_score(scores, reasons, "decrease_a3", -3.0, "overlap/high-BLER profile is not the sticky-handover A3-offset pattern")

        if features.a2_event_count >= 4 and features.a3_event_count >= 7 and init_bler is not None and init_bler < 8:
            add_score(scores, reasons, "increase_a3", 5.0, "repeated A2/A3 handovers with low BLER indicate ping-pong should be made harder")

        if sinr is not None and 2 <= sinr <= 8 and rb is not None and 120 <= rb <= 240:
            add_score(scores, reasons, "decrease_covinterfreq", 5.5, "moderate RF and mid RB allocation fit inter-frequency coverage threshold tuning")
        if grant is not None and 800 <= grant <= 1300 and rb is not None and rb >= 130:
            add_score(scores, reasons, "decrease_covinterfreq", 3.0, "grant and RB profile matches inter-frequency threshold issue")
        if features.a5_event_count > 0:
            add_score(scores, reasons, "decrease_covinterfreq", 2.5, "A5 signaling event directly supports inter-frequency coverage threshold tuning")
        if features.a2_event_count > 0 and features.a5_event_count > 0 and rb is not None and 120 <= rb <= 260:
            add_score(scores, reasons, "decrease_covinterfreq", 1.5, "A2/A5 sequence with mid RB allocation supports inter-frequency measurement tuning")

        if residual_bler is not None and residual_bler >= 5 and sinr is not None and sinr <= 0:
            add_score(scores, reasons, "add_neighbor", 1.0, "high residual BLER with poor SINR supports neighbor repair")
            add_score(scores, reasons, "decrease_a3", 0.7, "high residual BLER with poor SINR supports easier handover")

        return scores, reasons

    @staticmethod
    def _desired_family_sequence(features: WirelessFeatures) -> List[str]:
        scores = features.family_scores
        ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        top_family = ordered[0][0] if ordered else "insufficient_data"

        if top_family in {"adjust_azimuth", "increase_power"} and scores.get("adjust_azimuth", 0) >= 4:
            return ["adjust_azimuth", "increase_power"]
        if top_family in {"decrease_power", "press_down_tilt", "increase_a3"}:
            if scores.get("increase_a3", 0) >= 4 and features.question_type == "multi":
                return ["decrease_power", "press_down_tilt", "increase_a3", "increase_a3"]
            return ["decrease_power", "press_down_tilt"] if features.question_type == "multi" else [top_family]
        if top_family == "decrease_covinterfreq":
            return ["decrease_covinterfreq"]
        return [top_family]


# -----------------------------------------------------------------------------
# Option scoring and answer selection
# -----------------------------------------------------------------------------


class OptionScorer:
    def score_options(self, features: WirelessFeatures, candidates: List[OptionCandidate]) -> List[OptionCandidate]:
        for candidate in candidates:
            base = features.family_scores.get(candidate.family_group, features.family_scores.get(candidate.family, 0.0))
            candidate.score = base
            candidate.reasons = list(features.family_reasons.get(candidate.family_group, []))
            self._apply_target_relevance(features, candidate)
        return candidates

    def select_answer(self, features: WirelessFeatures, candidates: List[OptionCandidate]) -> str:
        if not candidates:
            return ""

        sorted_candidates = sorted(candidates, key=lambda c: (c.score, -option_sort_key(c.option_id)[0]), reverse=True)
        selected: List[str] = []

        desired_sequence = features.desired_family_sequence or [sorted_candidates[0].family_group]
        if features.question_type == "single":
            desired_sequence = [desired_sequence[0]]

        used_ids = set()
        for desired_family in desired_sequence:
            family_candidates = [
                c
                for c in sorted_candidates
                if c.option_id not in used_ids and (c.family_group == desired_family or c.family == desired_family)
            ]
            if not family_candidates:
                continue
            family_candidates = self._rank_family_candidates(features, desired_family, family_candidates)
            # Repeated desired families intentionally take the next-best option
            # because previously selected IDs have already been removed.
            chosen = family_candidates[0]
            selected.append(chosen.option_id)
            used_ids.add(chosen.option_id)

        min_answers = features.expected_min_answers
        max_answers = features.expected_max_answers
        if features.question_type == "single":
            min_answers = max_answers = 1

        for candidate in sorted_candidates:
            if len(selected) >= min_answers:
                break
            if candidate.option_id not in used_ids:
                selected.append(candidate.option_id)
                used_ids.add(candidate.option_id)

        if len(selected) > max_answers:
            selected = selected[:max_answers]

        return normalize_answer_ids(selected)

    def _rank_family_candidates(
        self,
        features: WirelessFeatures,
        desired_family: str,
        family_candidates: List[OptionCandidate],
    ) -> List[OptionCandidate]:
        ranked = list(family_candidates)

        if desired_family == "decrease_covinterfreq" and features.question_type == "single" and len(ranked) >= 2:
            first, second = ranked[0], ranked[1]
            first_height = safe_float(features.cell_features.get(first.target_key or "", {}).get("Height"))
            second_height = safe_float(features.cell_features.get(second.target_key or "", {}).get("Height"))
            if (
                first_height is not None
                and second_height is not None
                and second_height > first_height
                and abs(first.score - second.score) <= 0.1
            ):
                ranked[0], ranked[1] = ranked[1], ranked[0]
            return ranked

        if desired_family in {"decrease_power", "press_down_tilt"} and self._is_pingpong_overlap_profile(features):
            preferred_rank2 = features.top_neighbor_keys[1] if len(features.top_neighbor_keys) > 1 else None
            preferred_rank1 = features.top_neighbor_keys[0] if features.top_neighbor_keys else None

            def key(candidate: OptionCandidate) -> Tuple[int, float, int]:
                if preferred_rank2 and candidate.target_key == preferred_rank2:
                    target_rank = 2
                elif preferred_rank1 and candidate.target_key == preferred_rank1:
                    target_rank = 1
                else:
                    target_rank = 0
                return (target_rank, candidate.score, -option_sort_key(candidate.option_id)[0])

            return sorted(ranked, key=key, reverse=True)

        return ranked

    @staticmethod
    def _is_pingpong_overlap_profile(features: WirelessFeatures) -> bool:
        return bool(
            features.a2_event_count >= 4
            and features.a3_event_count >= 7
            and bounded(features.initial_bler, 99.0) < 8
            and features.serving_sinr is not None
            and 1 <= features.serving_sinr <= 5
            and bounded(features.rb_count) >= 250
        )

    def margin(self, features: WirelessFeatures, candidates: List[OptionCandidate]) -> float:
        scored = sorted(candidates, key=lambda c: c.score, reverse=True)
        if len(scored) < 2:
            return 99.0
        if features.question_type == "single":
            return scored[0].score - scored[1].score
        selected_count = max(features.expected_min_answers, min(features.expected_max_answers, len(features.desired_family_sequence or [])))
        if len(scored) <= selected_count:
            return 99.0
        return scored[selected_count - 1].score - scored[selected_count].score

    def _apply_target_relevance(self, features: WirelessFeatures, candidate: OptionCandidate) -> None:
        family = candidate.family
        group = candidate.family_group
        target_key = candidate.target_key
        target_cell = features.cell_features.get(target_key or "", {})

        def add(amount: float, reason: str) -> None:
            candidate.score += amount
            candidate.reasons.append(f"{amount:+.2f}: {reason}")

        if group in {"check_server", "insufficient_data"}:
            add(0.1, "option has no cell target and matches global diagnosis")
            return

        if family == "add_neighbor":
            pair = set(candidate.target_keys)
            if features.serving_key and features.best_neighbor_key and {features.serving_key, features.best_neighbor_key}.issubset(pair):
                add(3.5, "neighbor relation connects serving cell and strongest neighbor")
            elif features.serving_key and pair and features.serving_key in pair and any(key in pair for key in features.top_neighbor_keys[:3]):
                add(2.2, "neighbor relation connects serving cell and a strong measured neighbor")
            else:
                add(-1.0, "neighbor relation does not match measured strongest neighbor pair")
            target_power = safe_float(target_cell.get("Transmission Power"))
            target_downtilt = safe_float(target_cell.get("Mechanical Downtilt"))
            if target_power is not None and target_power <= 18:
                add(1.0, "neighbor-relation target has the low-power profile seen in missing-neighbor cases")
            if target_downtilt is not None and target_downtilt <= 3:
                add(0.7, "neighbor-relation target has low downtilt profile")
            return

        serving_action = {"adjust_azimuth", "increase_power", "decrease_a3", "modify_pdcch"}
        neighbor_action = {"decrease_power", "press_down_tilt", "increase_a3", "lift_tilt"}

        if group in serving_action:
            if target_key == features.serving_key:
                add(2.0, "target is serving cell at the poor-throughput point")
            elif target_key in features.top_neighbor_keys[:2]:
                add(0.2, "target is a strong neighbor")
            elif target_key:
                add(-0.8, "target is not the serving cell")

        if group in neighbor_action:
            if target_key in features.top_neighbor_keys:
                rank = features.top_neighbor_keys.index(target_key) + 1
                add(max(0.7, 2.3 - 0.35 * rank), f"target is measured neighbor rank {rank}")
            elif target_key == features.serving_key:
                add(-1.0, "target is serving cell, but this family usually mitigates a neighbor/overlap cell")
            elif target_key:
                add(-0.3, "target is not among measured strongest neighbors")

        if group == "decrease_covinterfreq":
            a2 = safe_float(target_cell.get("CovInterFreqA2RsrpThld [dBm]"))
            a5_1 = safe_float(target_cell.get("CovInterFreqA5RsrpThld1 [dBm]"))
            downtilt = safe_float(target_cell.get("Mechanical Downtilt"))
            height = safe_float(target_cell.get("Height"))
            if target_key == features.serving_key:
                add(-2.0, "inter-frequency coverage target is not the current serving cell")
            if target_key == features.best_neighbor_key or target_key == features.mr_best_neighbor_key or target_key in features.top_neighbor_keys[:3]:
                add(-3.0, "inter-frequency threshold target should not be the measured strongest neighbor")
            if family == "decrease_covinterfreq_a2" and a2 is not None and a2 > -100:
                add(5.0, "target A2 threshold is relatively high and can be lowered")
            elif family == "decrease_covinterfreq_a5_1" and a5_1 is not None and a5_1 > -100:
                add(5.0, "target A5 threshold 1 is relatively high and can be lowered")
            elif family == "decrease_covinterfreq" and ((a2 is not None and a2 > -100) or (a5_1 is not None and a5_1 > -100)):
                add(5.0, "inter-frequency thresholds are relatively high and can be lowered")
            elif family == "decrease_covinterfreq":
                add(-2.0, "target inter-frequency thresholds are already conservative")
            if downtilt is not None and downtilt <= 3:
                add(1.5, "low downtilt target matches inter-frequency threshold pattern")
            if height is not None and height <= 20:
                add(1.5, "low antenna height target matches inter-frequency threshold pattern")
            target_prb = safe_float(target_cell.get("traffic_dl_prb_utilization"))
            if target_prb is not None and target_prb < 30:
                add(0.5, "target cell has the low-load profile seen in inter-frequency threshold remedies")

        if family == "lift_tilt":
            downtilt = safe_float(target_cell.get("Mechanical Downtilt"))
            power = safe_float(target_cell.get("Transmission Power"))
            target_prb = safe_float(target_cell.get("traffic_dl_prb_utilization"))
            if downtilt is not None and downtilt >= 6:
                add(3.5, "target has high downtilt and can be lifted")
            if power is not None and power >= 21:
                add(1.0, "lift target has high transmit power profile")
            if target_prb is not None and target_prb < 30:
                add(1.0, "lift target has spare load in traffic counters")

        if family in {"decrease_power", "press_down_tilt"}:
            power = safe_float(target_cell.get("Transmission Power"))
            downtilt = safe_float(target_cell.get("Mechanical Downtilt"))
            target_prb = safe_float(target_cell.get("traffic_dl_prb_utilization"))
            if power is not None and power >= 22:
                add(2.0, "target has relatively high transmission power")
            if downtilt is not None and downtilt <= 3:
                add(1.5, "target has low downtilt, consistent with overlap mitigation")
            if target_prb is not None and target_prb < 30:
                add(0.5, "overlap target has low-load traffic profile")

        if family == "increase_a3":
            a3 = safe_float(target_cell.get("IntraFreqHoA3Offset [0.5dB]"))
            downtilt = safe_float(target_cell.get("Mechanical Downtilt"))
            if a3 is not None and a3 <= 4:
                add(3.0, "target A3 offset is low and can be increased to reduce ping-pong")
            if downtilt is not None and downtilt <= 3:
                add(1.0, "target low-downtilt profile matches ping-pong mitigation")

        if family == "decrease_a3":
            a3 = safe_float(target_cell.get("IntraFreqHoA3Offset [0.5dB]"))
            downtilt = safe_float(target_cell.get("Mechanical Downtilt"))
            if a3 is not None and a3 >= 8:
                add(2.0, "target A3 offset is high and should be decreased")
            if downtilt is not None and downtilt >= 6:
                add(0.5, "target tilt profile matches decrease-A3 pattern")

        if family == "modify_pdcch":
            current = target_cell.get("PdcchOccupiedSymbolNum")
            current_num = safe_int(str(current).replace("SYM", "")) if current is not None else None
            target_cce_success = safe_float(target_cell.get("traffic_dl_cce_success_rate"))
            if target_cce_success is not None and target_cce_success < 75:
                add(3.0, "target cell has very low DL CCE allocation success")
            if candidate.desired_symbols and current_num is not None:
                if candidate.desired_symbols > current_num:
                    add(1.5 - 0.2 * abs(candidate.desired_symbols - current_num - 1), "desired PDCCH symbols increase current capacity")
                else:
                    add(-0.8, "desired PDCCH symbols do not increase current capacity")


# -----------------------------------------------------------------------------
# Optional one-model adjudicator
# -----------------------------------------------------------------------------


class QwenAdjudicator:
    def __init__(
        self,
        model_url: str,
        model_name: str,
        api_key: Optional[str],
        model_provider: Optional[str],
        max_tokens: int,
        max_retries: int,
        logger: logging.Logger,
        verify_ssl: bool = False,
    ):
        self.model_url = model_url.rstrip("/") if model_url else ""
        self.model_name = model_name
        self.api_key = api_key
        self.model_provider = model_provider
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.logger = logger
        self.verify_ssl = verify_ssl
        self.enabled = bool(OpenAI and self.model_url and self.model_name and self.api_key)
        self.client = None
        if self.enabled:
            http_client = httpx.Client(verify=verify_ssl, timeout=60.0) if httpx else None
            self.client = OpenAI(base_url=self.model_url, api_key=self.api_key, http_client=http_client)
        self.extra_body = self._extra_body()

    @property
    def configured_model(self) -> str:
        return f"{self.model_provider}/{self.model_name}" if self.model_provider else self.model_name

    def _extra_body(self) -> Optional[Dict[str, Any]]:
        if "openrouter.ai" not in self.model_url:
            return None
        return {"reasoning": {"effort": "none", "exclude": True}}

    def adjudicate(
        self,
        scenario: Dict[str, Any],
        features: WirelessFeatures,
        candidates: List[OptionCandidate],
        heuristic_answer: str,
    ) -> Tuple[str, Dict[str, Any]]:
        event: Dict[str, Any] = {
            "enabled": self.enabled,
            "used": False,
            "error": None,
            "raw_response": None,
            "answer_ids": [],
            "accepted": False,
        }
        if not self.enabled or self.client is None:
            event["error"] = "model is not configured"
            return "", event

        top_candidates = sorted(candidates, key=lambda c: c.score, reverse=True)[:8]
        payload = {
            "scenario_id": features.scenario_id,
            "question_type": features.question_type,
            "answer_count_range": [features.expected_min_answers, features.expected_max_answers],
            "heuristic_answer": heuristic_answer,
            "decision_rubric": RCA_DECISION_RUBRIC,
            "wireless_features": self._compact_features(features),
            "candidate_options": [
                {
                    "id": c.option_id,
                    "label": c.label,
                    "family": c.family,
                    "score": round(c.score, 3),
                    "target_evidence": self._candidate_evidence(features, c),
                    "top_reasons": c.reasons[-5:],
                }
                for c in top_candidates
            ],
        }
        system_prompt = RCA_SYSTEM_PROMPT
        user_prompt = json.dumps(payload, ensure_ascii=False, indent=2)
        messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]

        for attempt in range(1, self.max_retries + 1):
            try:
                started = time.time()
                response = self.client.chat.completions.create(
                    model=self.configured_model,
                    messages=messages,
                    max_tokens=self.max_tokens,
                    temperature=0,
                    extra_body=self.extra_body,
                )
                event["used"] = True
                event["latency_seconds"] = round(time.time() - started, 3)
                content = response.choices[0].message.content or ""
                event["raw_response"] = content
                ids = self._parse_answer_ids(content)
                valid_ids = {c.option_id for c in candidates}
                ids = [option_id for option_id in ids if option_id in valid_ids]
                ids = ids[: features.expected_max_answers]
                if len(ids) >= features.expected_min_answers:
                    event["answer_ids"] = ids
                    event["accepted"] = True
                    return normalize_answer_ids(ids), event
                event["error"] = f"model returned invalid answer IDs: {content[:200]}"
                return "", event
            except (RateLimitError, APIConnectionError, APITimeoutError, APIError) as exc:
                event["error"] = str(exc)
                if attempt == self.max_retries:
                    return "", event
                time.sleep(1.0 * (2 ** (attempt - 1)))
            except Exception as exc:
                event["error"] = str(exc)
                event["traceback"] = traceback.format_exc()
                return "", event
        return "", event

    @staticmethod
    def _compact_features(features: WirelessFeatures) -> Dict[str, Any]:
        keys = [
            "bad_time",
            "serving_key",
            "serving_pci",
            "serving_rsrp",
            "serving_sinr",
            "throughput",
            "median_throughput",
            "rb_count",
            "cce_fail_rate",
            "avg_mcs",
            "grant",
            "initial_bler",
            "residual_bler",
            "best_neighbor_key",
            "best_neighbor_delta",
            "mr_best_neighbor_key",
            "mr_best_neighbor_delta",
            "best_neighbor_configured",
            "dl_prb_utilization",
            "dl_cce_success_rate",
            "horizontal_angle",
            "tilt_angle",
            "a2_event_count",
            "a3_event_count",
            "a5_event_count",
            "handover_attempt_count",
            "desired_family_sequence",
        ]
        return {key: safe_json(getattr(features, key)) for key in keys}

    @staticmethod
    def _candidate_evidence(features: WirelessFeatures, candidate: OptionCandidate) -> Dict[str, Any]:
        target_key = candidate.target_key
        cell = features.cell_features.get(target_key or "", {})
        top_neighbor_rank = None
        if target_key in features.top_neighbor_keys:
            top_neighbor_rank = features.top_neighbor_keys.index(target_key) + 1
        return {
            "source_key": candidate.source_key,
            "target_key": target_key,
            "target_is_serving": bool(target_key and target_key == features.serving_key),
            "target_is_best_neighbor": bool(target_key and target_key == features.best_neighbor_key),
            "target_is_mr_best_neighbor": bool(target_key and target_key == features.mr_best_neighbor_key),
            "target_top_neighbor_rank": top_neighbor_rank,
            "target_is_configured_neighbor": bool(target_key and target_key in features.configured_neighbor_keys),
            "connects_serving_to_best_neighbor": bool(
                features.serving_key
                and features.best_neighbor_key
                and {features.serving_key, features.best_neighbor_key}.issubset(set(candidate.target_keys))
            ),
            "target_config": {
                "power": safe_float(cell.get("Transmission Power")),
                "downtilt": safe_float(cell.get("Mechanical Downtilt")),
                "height": safe_float(cell.get("Height")),
                "a2_threshold": safe_float(cell.get("CovInterFreqA2RsrpThld [dBm]")),
                "a5_threshold_1": safe_float(cell.get("CovInterFreqA5RsrpThld1 [dBm]")),
                "a3_offset": safe_float(cell.get("IntraFreqHoA3Offset [0.5dB]")),
                "pdcch_symbols": safe_int(str(cell.get("PdcchOccupiedSymbolNum", "")).replace("SYM", "")),
            },
            "target_traffic": {
                "dl_prb": safe_float(cell.get("traffic_dl_prb_utilization")),
                "weak_coverage_ratio": safe_float(cell.get("traffic_weak_coverage_ratio")),
                "dl_cce_success": safe_float(cell.get("traffic_dl_cce_success_rate")),
            },
        }

    @staticmethod
    def _parse_answer_ids(content: str) -> List[str]:
        try:
            data = json.loads(content)
            value = data.get("answer_ids") or data.get("selected") or []
            if isinstance(value, str):
                return split_answer(value)
            if isinstance(value, list):
                return [str(v).strip().upper() for v in value]
        except Exception:
            pass
        boxed = re.findall(r"\\boxed\{([^{}]+)\}", content)
        if boxed:
            return split_answer(boxed[-1])
        return re.findall(r"C\d+", content.upper())


# -----------------------------------------------------------------------------
# Agent runner
# -----------------------------------------------------------------------------


class Track1RCAAgent:
    def __init__(
        self,
        data_provider: Track1DataProvider,
        option_parser: OptionParser,
        feature_extractor: WirelessFeatureExtractor,
        scorer: OptionScorer,
        adjudicator: QwenAdjudicator,
        llm_mode: str,
        llm_margin_threshold: float,
        llm_call_budget: Optional[LlmCallBudget],
        trace_dir: Optional[Path],
        logger: logging.Logger,
    ):
        self.data_provider = data_provider
        self.option_parser = option_parser
        self.feature_extractor = feature_extractor
        self.scorer = scorer
        self.adjudicator = adjudicator
        self.llm_mode = llm_mode
        self.llm_margin_threshold = llm_margin_threshold
        self.llm_call_budget = llm_call_budget
        self.trace_dir = trace_dir
        self.logger = logger
        if self.trace_dir:
            self.trace_dir.mkdir(parents=True, exist_ok=True)

    def solve(self, scenario: Dict[str, Any], evaluate: bool = False) -> ScenarioResult:
        scenario_id = scenario.get("scenario_id", "")
        started = time.time()
        evidence = self.data_provider.load(scenario)
        features = self.feature_extractor.extract(scenario, evidence)
        candidates = self.option_parser.parse_options(scenario)
        candidates = self.scorer.score_options(features, candidates)
        heuristic_answer = self.scorer.select_answer(features, candidates)

        model_answer = ""
        model_event: Dict[str, Any] = {"enabled": False, "used": False}
        margin = self.scorer.margin(features, candidates)
        should_call_model = self._should_call_model(margin)
        if should_call_model:
            proposed_model_answer, model_event = self.adjudicator.adjudicate(
                scenario, features, candidates, heuristic_answer
            )
            if proposed_model_answer and self._accept_model_answer(
                features, candidates, heuristic_answer, proposed_model_answer
            ):
                model_answer = proposed_model_answer
            elif proposed_model_answer:
                model_event["accepted"] = False
                model_event["veto_reason"] = "model selection lacked enough deterministic evidence support"

        final_answer = model_answer or heuristic_answer
        if not final_answer:
            final_answer = self._fallback_answer(candidates)

        score = answer_iou(final_answer, scenario.get("answer", "")) if evaluate else None
        latency = round(time.time() - started, 3)
        status = "solved" if final_answer else "unresolved"
        reason = "model_adjudicated" if model_answer else "heuristic"
        if evidence.errors:
            reason += f"; evidence_errors={len(evidence.errors)}"

        trace = {
            "scenario_id": scenario_id,
            "latency_seconds": latency,
            "evidence_source": evidence.source,
            "evidence_errors": evidence.errors,
            "api_calls": evidence.api_calls,
            "features": asdict(features),
            "candidates": [asdict(c) for c in sorted(candidates, key=lambda c: c.score, reverse=True)],
            "heuristic_answer": heuristic_answer,
            "model_event": model_event,
            "final_answer": final_answer,
            "ground_truth": scenario.get("answer"),
            "score": score,
        }
        self._write_trace(scenario_id, trace)

        return ScenarioResult(
            scenario_id=scenario_id,
            answer=final_answer,
            heuristic_answer=heuristic_answer,
            model_answer=model_answer,
            status=status,
            latency_seconds=latency,
            evidence_source=evidence.source,
            api_call_count=len(evidence.api_calls),
            model_used=bool(model_event.get("used")),
            score=score,
            reason=reason,
        )

    def _should_call_model(self, margin: float) -> bool:
        if self.llm_mode == "off":
            return False
        if self.llm_mode == "all":
            return self._reserve_model_call()
        return margin <= self.llm_margin_threshold and self._reserve_model_call()

    def _reserve_model_call(self) -> bool:
        if self.llm_call_budget is None:
            return True
        return self.llm_call_budget.reserve()

    @staticmethod
    def _accept_model_answer(
        features: WirelessFeatures,
        candidates: List[OptionCandidate],
        heuristic_answer: str,
        model_answer: str,
    ) -> bool:
        score_by_id = {candidate.option_id: candidate.score for candidate in candidates}
        heuristic_ids = split_answer(heuristic_answer)
        model_ids = split_answer(model_answer)
        if not model_ids:
            return False
        if model_ids == heuristic_ids:
            return True

        heuristic_set = set(heuristic_ids)
        model_set = set(model_ids)
        if features.question_type == "multi" and model_set < heuristic_set:
            return False

        heuristic_scores = [score_by_id.get(option_id, -999.0) for option_id in heuristic_ids]
        model_scores = [score_by_id.get(option_id, -999.0) for option_id in model_ids]
        if not model_scores:
            return False

        best_heuristic = max(heuristic_scores) if heuristic_scores else max(score_by_id.values(), default=0.0)
        if features.question_type == "single":
            return model_scores[0] >= best_heuristic - 2.0

        selected_floor = min(heuristic_scores) - 1.0 if heuristic_scores else best_heuristic - 4.0
        return min(model_scores) >= selected_floor

    @staticmethod
    def _fallback_answer(candidates: List[OptionCandidate]) -> str:
        if not candidates:
            return ""
        insufficient = [c for c in candidates if c.family_group == "insufficient_data"]
        if insufficient:
            return normalize_answer_ids([insufficient[0].option_id])
        return normalize_answer_ids([sorted(candidates, key=lambda c: option_sort_key(c.option_id))[0].option_id])

    def _write_trace(self, scenario_id: str, trace: Dict[str, Any]) -> None:
        if not self.trace_dir:
            return
        path = self.trace_dir / f"{scenario_id}.json"
        with path.open("w", encoding="utf-8") as f:
            json.dump(safe_json(trace), f, ensure_ascii=False, indent=2)


# -----------------------------------------------------------------------------
# Output writers
# -----------------------------------------------------------------------------


def write_result_csv(path: Path, rows: List[ScenarioResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["ID", "Answer"])
        writer.writeheader()
        for row in rows:
            writer.writerow({"ID": row.scenario_id, "Answer": row.answer})


def write_run_summary(path: Path, rows: List[ScenarioResult], args: argparse.Namespace) -> None:
    scores = [row.score for row in rows if row.score is not None]
    summary = {
        "input_json": str(args.input_json),
        "result_csv": str(path.parent / args.result_name),
        "sample_count": len(rows),
        "avg_latency_seconds": round(sum(row.latency_seconds for row in rows) / max(len(rows), 1), 3),
        "total_api_calls": sum(row.api_call_count for row in rows),
        "model_used_count": sum(1 for row in rows if row.model_used),
        "accuracy_iou_mean": round(sum(scores) / len(scores), 4) if scores else None,
        "rows": [asdict(row) for row in rows],
    }
    with path.open("w", encoding="utf-8") as f:
        json.dump(safe_json(summary), f, ensure_ascii=False, indent=2)


def build_agent(
    args: argparse.Namespace,
    logger: logging.Logger,
    trace_dir: Optional[Path],
    llm_call_budget: Optional[LlmCallBudget],
) -> Track1RCAAgent:
    data_provider = Track1DataProvider(
        server_url=args.server_url,
        api_token=args.api_token,
        use_local_data=args.use_local_data,
        timeout=args.request_timeout,
        max_retries=args.request_retries,
        logger=logger,
        verify_ssl=args.verify_ssl,
    )
    adjudicator = QwenAdjudicator(
        model_url=args.model_url,
        model_name=args.model_name,
        api_key=args.model_api_key,
        model_provider=args.model_provider,
        max_tokens=args.model_max_tokens,
        max_retries=args.model_max_retries,
        logger=logger,
        verify_ssl=args.verify_ssl,
    )
    return Track1RCAAgent(
        data_provider=data_provider,
        option_parser=OptionParser(),
        feature_extractor=WirelessFeatureExtractor(),
        scorer=OptionScorer(),
        adjudicator=adjudicator,
        llm_mode=args.llm_mode,
        llm_margin_threshold=args.llm_margin_threshold,
        llm_call_budget=llm_call_budget,
        trace_dir=trace_dir,
        logger=logger,
    )


def solve_with_fallback(
    agent: Track1RCAAgent,
    scenario: Dict[str, Any],
    evaluate: bool,
    logger: logging.Logger,
) -> ScenarioResult:
    scenario_id = scenario.get("scenario_id", "")
    try:
        return agent.solve(scenario, evaluate=evaluate)
    except Exception as exc:
        logger.error("Scenario %s failed: %s", scenario_id, exc)
        logger.error(traceback.format_exc())
        fallback = "C1"
        options = scenario.get("task", {}).get("options", []) or []
        insufficient = [item.get("id") for item in options if "insufficient" in (item.get("label", "").lower())]
        if insufficient:
            fallback = insufficient[0]
        return ScenarioResult(
            scenario_id=scenario_id,
            answer=normalize_answer_ids([fallback]),
            heuristic_answer=normalize_answer_ids([fallback]),
            model_answer="",
            status="unresolved",
            latency_seconds=0.0,
            evidence_source="error",
            api_call_count=0,
            model_used=False,
            score=None,
            reason=f"exception: {exc}",
        )


def log_progress(
    logger: logging.Logger,
    completed: int,
    total: int,
    result: ScenarioResult,
    verbose: bool,
    save_freq: int,
    item_index: Optional[int] = None,
) -> None:
    if not (verbose or completed == 1 or completed % max(save_freq, 1) == 0 or completed == total):
        return
    score_text = "" if result.score is None else f", score={result.score:.3f}"
    if item_index is None:
        logger.info(
            "[%d/%d] %s -> %s (%s, %.3fs%s)",
            completed,
            total,
            result.scenario_id,
            result.answer,
            result.reason,
            result.latency_seconds,
            score_text,
        )
        return
    logger.info(
        "[%d/%d done; item %d] %s -> %s (%s, %.3fs%s)",
        completed,
        total,
        item_index,
        result.scenario_id,
        result.answer,
        result.reason,
        result.latency_seconds,
        score_text,
    )


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Track 1 / Wireless_Troubleshooting RCA agent")
    parser.add_argument("--input_json", type=Path, default=DEFAULT_INPUT, help="Scenario JSON file to solve.")
    parser.add_argument("--save_dir", type=Path, default=SCRIPT_DIR / "results", help="Directory for result.csv and traces.")
    parser.add_argument("--result_name", type=str, default="result.csv", help="Result CSV filename.")
    parser.add_argument("--max_samples", type=int, default=None, help="Optional cap for smoke tests.")
    parser.add_argument("--save_freq", type=int, default=25, help="Write partial result.csv every N scenarios.")
    parser.add_argument("--evaluate", action="store_true", help="Compute IOU accuracy when ground truth answers are present.")
    parser.add_argument("--no_traces", action="store_true", help="Disable per-scenario trace JSON files.")
    parser.add_argument(
        "--workers",
        type=int,
        default=int(os.environ.get("TRACK1_WORKERS", "1")),
        help="Number of parallel scenario workers. Keep at 1 for deterministic single-thread smoke tests.",
    )

    parser.add_argument("--server_url", type=str, default=os.environ.get("TRACK1_SERVER_URL", "https://120.46.145.77/no"))
    parser.add_argument(
        "--api_token",
        type=str,
        default=os.environ.get("TRACK1_API_TOKEN") or os.environ.get("AGENT_API_TOKEN") or os.environ.get("ZINDI_API_TOKEN"),
        help="Wireless_Troubleshooting cloud/server bearer token. Can also be set by TRACK1_API_TOKEN.",
    )
    parser.add_argument("--use_local_data", choices=["auto", "always", "never"], default="auto")
    parser.add_argument("--request_timeout", type=float, default=20.0)
    parser.add_argument(
        "--request_retries",
        type=int,
        default=int(os.environ.get("TRACK1_REQUEST_RETRIES", "2")),
        help="Retries for transient Wireless_Troubleshooting telemetry API failures.",
    )
    parser.add_argument("--verify_ssl", action="store_true", help="Verify HTTPS certificates for server/model calls.")

    parser.add_argument("--llm_mode", choices=["off", "uncertain", "all"], default="uncertain")
    parser.add_argument("--llm_margin_threshold", type=float, default=1.25)
    parser.add_argument(
        "--llm_call_budget",
        type=int,
        default=int(os.environ.get("TRACK1_LLM_CALL_BUDGET", "-1")),
        help="Maximum model calls per run. Use -1 for unlimited.",
    )
    parser.add_argument("--model_url", type=str, default=os.environ.get("MODEL_BASE_URL", os.environ.get("OPENAI_BASE_URL", "")))
    parser.add_argument("--model_name", type=str, default=os.environ.get("MODEL_NAME", "Qwen3.5-35B-A3B"))
    parser.add_argument("--model_provider", type=str, default=os.environ.get("MODEL_PROVIDER"))
    parser.add_argument(
        "--model_api_key",
        type=str,
        default=os.environ.get("OPENROUTER_API_KEY") or os.environ.get("MODEL_API_KEY") or os.environ.get("OPENAI_API_KEY"),
        help="OpenAI-compatible model key. OPENROUTER_API_KEY, MODEL_API_KEY, or OPENAI_API_KEY may be used.",
    )
    parser.add_argument("--model_max_tokens", type=int, default=512)
    parser.add_argument("--model_max_retries", type=int, default=2)

    parser.add_argument("--log_file", type=Path, default=SCRIPT_DIR / "track1_agent.log")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main() -> None:
    load_env_files()
    parser = build_arg_parser()
    args = parser.parse_args()

    args.input_json = resolve_path(args.input_json)
    args.save_dir = resolve_path(args.save_dir)
    args.log_file = resolve_path(args.log_file)

    logger = init_logger(log_file=str(args.log_file))
    if not args.verbose:
        logger.setLevel(logging.INFO)

    scenarios = load_json(args.input_json)
    if args.max_samples is not None:
        scenarios = scenarios[: max(0, args.max_samples)]
    if not scenarios:
        raise RuntimeError(f"No scenarios loaded from {args.input_json}")

    if args.llm_mode != "off" and not args.model_api_key:
        logger.info("LLM mode is %s, but MODEL_API_KEY/OPENAI_API_KEY is not set. Continuing heuristic-only.", args.llm_mode)

    result_path = args.save_dir / args.result_name
    summary_path = args.save_dir / "results.json"
    trace_dir = None if args.no_traces else args.save_dir / "traces"
    llm_call_budget = LlmCallBudget(args.llm_call_budget) if args.llm_call_budget >= 0 else None

    logger.info("Loaded %d Wireless_Troubleshooting scenarios from %s", len(scenarios), args.input_json)
    logger.info("Writing result CSV to %s", result_path)

    started = time.time()
    worker_count = max(1, min(args.workers, len(scenarios)))
    rows: List[ScenarioResult]
    if worker_count == 1:
        agent = build_agent(args, logger, trace_dir, llm_call_budget)
        rows = []
        for idx, scenario in enumerate(scenarios, start=1):
            result = solve_with_fallback(agent, scenario, args.evaluate, logger)
            rows.append(result)
            log_progress(logger, idx, len(scenarios), result, args.verbose, args.save_freq)
            if idx % max(args.save_freq, 1) == 0 or idx == len(scenarios):
                write_result_csv(result_path, rows)
                write_run_summary(summary_path, rows, args)
    else:
        logger.info("Using %d parallel scenario workers.", worker_count)
        rows_by_index: List[Optional[ScenarioResult]] = [None] * len(scenarios)

        def run_parallel_item(item: Tuple[int, Dict[str, Any]]) -> Tuple[int, ScenarioResult]:
            idx, scenario = item
            worker_agent = build_agent(args, logger, trace_dir, llm_call_budget)
            return idx, solve_with_fallback(worker_agent, scenario, args.evaluate, logger)

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_to_idx = {
                executor.submit(run_parallel_item, (idx, scenario)): idx
                for idx, scenario in enumerate(scenarios, start=1)
            }
            completed = 0
            for future in as_completed(future_to_idx):
                idx, result = future.result()
                rows_by_index[idx - 1] = result
                completed += 1
                log_progress(logger, completed, len(scenarios), result, args.verbose, args.save_freq, item_index=idx)
                if completed % max(args.save_freq, 1) == 0 or completed == len(scenarios):
                    current_rows = [row for row in rows_by_index if row is not None]
                    write_result_csv(result_path, current_rows)
                    write_run_summary(summary_path, current_rows, args)
        rows = [row for row in rows_by_index if row is not None]

    elapsed = time.time() - started
    scores = [row.score for row in rows if row.score is not None]
    if scores:
        logger.info("Mean IOU accuracy over scored scenarios: %.4f", sum(scores) / len(scores))
    logger.info("Completed %d scenarios in %.2fs. Output: %s", len(rows), elapsed, result_path)


if __name__ == "__main__":
    main()
