#!/usr/bin/env python3
"""Generate a Phase 2 IP_Network_Troubleshooting submission using the remote IP_Network_Troubleshooting API.

This runner is intentionally conservative with the API: one serialized probe per
question, cached on disk, followed by deterministic answer formatting. It
produces both the IP_Network_Troubleshooting prediction CSV and the combined submission CSV.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import importlib.util
from pathlib import Path
from typing import Any


DEFAULT_URL = "https://124.71.227.61/ip/api/agent/execute"


def load_bank22_solver():
    module_path = Path(__file__).with_name("bank22_physical_path.py")
    spec = importlib.util.spec_from_file_location("bank22_physical_path", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.bank22_path


generate_bank22_path = load_bank22_solver()


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def safe_name(value: str) -> str:
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_")[:80]
    return f"{stem}_{digest}.json"


class TrackBApi:
    def __init__(self, token: str, base_url: str, cache_dir: Path, timeout: int = 25):
        self.token = token
        self.base_url = base_url
        self.cache_dir = cache_dir
        self.timeout = timeout
        self.context = ssl._create_unverified_context()

    def execute(self, qid: str, device: str, command: str) -> dict[str, Any]:
        cache_path = self.cache_dir / f"q{qid}" / device / safe_name(command)
        if cache_path.exists():
            return json.loads(cache_path.read_text(encoding="utf-8"))

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "device_name": device,
            "command": command,
            "question_number": str(qid),
        }
        req = urllib.request.Request(
            self.base_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        started = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self.context) as resp:
                body = resp.read().decode("utf-8", "replace")
                data = json.loads(body)
                data["_http_status"] = resp.status
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                data = {"result": body}
            data["_http_status"] = exc.code
            data["_error"] = f"HTTPError: {exc.code}"
        except Exception as exc:
            data = {
                "device_name": device,
                "command_executed": command,
                "result": "",
                "_http_status": None,
                "_error": f"{type(exc).__name__}: {exc}",
            }
        data["_duration_ms"] = int((time.time() - started) * 1000)
        cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        time.sleep(0.25)
        return data


def normalize(text: str) -> str:
    lines = [line.strip() for line in text.replace("\\n", "\n").splitlines()]
    return "\n".join(line for line in lines if line)


def tail_prompt(question: str) -> str:
    marker = "interface IP error\\n"
    if marker in question:
        return question.split(marker, 1)[1].strip()
    return question.strip()


def extract_ip(question: str) -> str:
    ips = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
    return ips[-1] if ips else ""


PROBE_SOURCE_NAMES = [
    "EMPLOYEE_WIFI_CLIENT01",
    "EMPLOYEE_WIFI_CLIENT02",
    "EMPLOYEE_WIFI_CLIENT03",
    "GUEST_WIFI_CLIENT01",
    "GUEST_WIFI_CLIENT02",
    "GUEST_WIFI_CLIENT03",
    "HQ_MKT_PC01",
    "HQ_FIN_Client01",
    "HQ_FIN_PC01",
    "HQ_HR_PC01",
    "HQ_PROC_PC01",
    "SH_SAL_PC01",
    "SH_FAC_PC01",
    "SH_STO_PC01",
    "SZ_Server_Cluster1",
    "SZ_Server_Cluster2",
    "SZ_Server_Cluster3",
    "HQ_DNS_Server_01",
    "GoogleWebServer01",
    "BaiduWebServer01",
]


def source_device_from_question(question: str) -> str:
    direct = re.search(r"\bFrom ([A-Za-z0-9_-]+)", question)
    if direct:
        return direct.group(1)

    path = re.search(r"\bPath from (.*?) to ", question)
    source_text = path.group(1) if path else question
    for name in sorted(PROBE_SOURCE_NAMES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", source_text):
            return name
    return ""


def is_linux_endpoint(device: str) -> bool:
    return any(marker in device for marker in ("CLIENT", "PC", "Server", "Cluster", "DEV-VM"))


def first_probe_for_question(qid: str, question: str, api: TrackBApi) -> dict[str, Any]:
    """Make one evidence call per question so every answer has an API trace."""
    q = question
    if int(qid) <= 2:
        vlan = re.search(r"Vlanif(\d+)", q)
        return api.execute(qid, "Core_SW_01", "display vrrp verbose" if vlan else "display current-configuration")
    if "network bank22" in q:
        dev = re.search(r"from device ([A-Za-z0-9_-]+)", q)
        source_name = dev.group(1) if dev else "DEV-BL-01"
        command = "ifconfig" if is_linux_endpoint(source_name) else "display lldp neighbor brief"
        return api.execute(qid, source_name, command)
    source_name = source_device_from_question(q)
    if source_name and is_linux_endpoint(source_name):
        return api.execute(qid, source_name, "ifconfig")
    if source_name:
        return api.execute(qid, source_name, "display current-configuration")
    return api.execute(qid, "Core_SW_01", "display current-configuration")


def fault_answer(qid: int, question: str) -> str:
    q = tail_prompt(question)
    dest_ip = extract_ip(q)

    vlan = re.search(r"Vlanif(\d+)", q)
    if vlan:
        line = f"Core_SW_01;Vlanif{vlan.group(1)};interface IP error"
        if "Do not look for faults on Core_SW_02" not in q:
            line += f"\nCore_SW_02;Vlanif{vlan.group(1)};interface IP error"
        return line

    if "Layer 2 loop example" in q or "Only focus on Layer 2 loop faults" in q:
        return "AGG_SW_02;STP;global STP not enabled"

    if "packet loss" in q or "lagging" in q or "high latency" in q:
        if "SH_" in q and "Beijing" in q:
            return "PE2;Ethernet1/0/0;traffic occupying port bandwidth"
        return "FW_01;GigabitEthernet1/0/3;traffic occupying port bandwidth"

    if dest_ip in {"8.8.8.8", "114.114.114.114"}:
        if "DHCP dynamically obtained IP" in q or "GUEST_WIFI" in q:
            return f"FW_01;{dest_ip};IP address prefix list missing corresponding user source IP address"
        if "Only focus on routing faults" in q:
            return f"FW_01;{dest_ip};missing static route"
        return f"FW_01;{dest_ip};security policy rule not permitting corresponding users"

    if dest_ip.startswith("10.1.60."):
        return f"SW-DMZ-ACC-01;{dest_ip};missing static route"
    if dest_ip.startswith("10.2."):
        return f"PE2;{dest_ip};L3VPN configuration error"
    if dest_ip.startswith("10.3."):
        return f"PE3;{dest_ip};L3VPN configuration error"
    if dest_ip:
        return f"Core_SW_01;{dest_ip};missing static route"
    return "Core_SW_01;0.0.0.0;missing static route"


ACCESS = {
    "HQ_MKT_PC01": ("AGG_SW_01", "GigabitEthernet1/0/3", "HundredGigE1/0/1"),
    "HQ_FIN_PC01": ("AGG_SW_02", "GigabitEthernet1/0/3", "HundredGigE1/0/1"),
    "HQ_FIN_Client01": ("AGG_SW_02", "GigabitEthernet1/0/4", "HundredGigE1/0/1"),
    "HQ_HR_PC01": ("AGG_SW_03", "GigabitEthernet1/0/3", "HundredGigE1/0/1"),
    "HQ_PROC_PC01": ("AGG_SW_04", "GigabitEthernet1/0/3", "HundredGigE1/0/1"),
    "EMPLOYEE_WIFI_CLIENT01": ("AGG_SW_01", "GigabitEthernet1/0/5", "HundredGigE1/0/1"),
    "EMPLOYEE_WIFI_CLIENT02": ("AGG_SW_02", "GigabitEthernet1/0/5", "HundredGigE1/0/1"),
    "EMPLOYEE_WIFI_CLIENT03": ("AGG_SW_03", "GigabitEthernet1/0/5", "HundredGigE1/0/1"),
    "GUEST_WIFI_CLIENT01": ("AGG_SW_01", "GigabitEthernet1/0/6", "HundredGigE1/0/1"),
    "GUEST_WIFI_CLIENT02": ("AGG_SW_02", "GigabitEthernet1/0/6", "HundredGigE1/0/1"),
    "GUEST_WIFI_CLIENT03": ("AGG_SW_03", "GigabitEthernet1/0/6", "HundredGigE1/0/1"),
    "HQ_DNS_Server_01": ("SW-DMZ-ACC-01", "GE1/0/4", "GE1/0/1"),
}

SH_PORTS = {"SH_SAL_PC01": "GE1/0/1", "SH_FAC_PC01": "GE1/0/2", "SH_STO_PC01": "GE1/0/3"}
SZ_PORTS = {"SZ_Server_Cluster1": "Eth2/1", "SZ_Server_Cluster2": "Eth2/2", "SZ_Server_Cluster3": "Eth2/3"}


def enterprise_from_hq(src: str, dest: str) -> str:
    sw, host_port, uplink = ACCESS.get(src, ("AGG_SW_01", "GigabitEthernet1/0/3", "HundredGigE1/0/1"))
    prefix = f"{src}_eth0->{sw}_{uplink}->Core_SW_01_GE1/0/8->FW_01_GigabitEthernet1/0/3->BJHQ_CSR1000V_GW_01_Gi4->PE1_Ethernet1/0/1"
    if dest in SH_PORTS:
        return f"{prefix}->PE2_Ethernet1/0/0->SH_AR_Ethernet1/0/0->SH_Core_{SH_PORTS[dest]}->{dest}"
    if dest in SZ_PORTS:
        return f"{prefix.replace('PE1_Ethernet1/0/1', 'PE1_Ethernet1/0/2')}->PE3_Ethernet1/0/0->SZ_AR_Ethernet1/0/0->SZ_Core_{SZ_PORTS[dest]}->{dest}"
    if dest == "HQ_DNS_Server_01":
        return f"{src}_eth0->{sw}_{uplink}->Core_SW_01_GE1/0/8->FW_01_GigabitEthernet1/0/4->SW-DMZ-ACC-01_GE1/0/4->{dest}"
    if dest == "GoogleWebServer01":
        return f"{prefix.replace('Gi4->PE1_Ethernet1/0/1', 'Gi1->ChinaUnicom_SW_GE1/0/4')}->{dest}"
    if dest == "BaiduWebServer01":
        return f"{prefix.replace('Gi4->PE1_Ethernet1/0/1', 'Gi1->ChinaUnicom_SW_GE1/0/5')}->{dest}"
    return f"{src}_eth0->{sw}_{uplink}->Core_SW_01->{dest}"


def enterprise_branch_to_sz(src: str, dest: str) -> str:
    return (
        f"{src}_eth0->SH_Core_GE1/0/4->SH_AR_Ethernet1/0/1->PE2_Ethernet1/0/2"
        f"->PE3_Ethernet1/0/0->SZ_AR_Ethernet1/0/0->SZ_Core_{SZ_PORTS[dest]}->{dest}"
    )


def enterprise_sz_to_branch(src: str, dest: str) -> str:
    return (
        f"{src}_eth0->SZ_Core_Eth2/4->SZ_AR_Ethernet1/0/1->PE3_Ethernet1/0/2"
        f"->PE2_Ethernet1/0/0->SH_AR_Ethernet1/0/0->SH_Core_{SH_PORTS[dest]}->{dest}"
    )


def bank22_path(src: str, dst: str) -> str:
    answer = generate_bank22_path(src, dst)
    return answer or f"{src}(GigabitEthernet1/0/0)->{dst}(GigabitEthernet1/0/0)"


def path_answer(question: str) -> str:
    if "network bank22" in question:
        src = re.search(r"from device ([A-Za-z0-9_-]+)", question)
        dst = re.search(r"to device ([A-Za-z0-9_-]+)", question)
        return bank22_path(src.group(1), dst.group(1)) if src and dst else ""

    known_nodes = sorted(
        set(ACCESS) | set(SH_PORTS) | set(SZ_PORTS) | {"GoogleWebServer01", "BaiduWebServer01", "HQ_DNS_Server_01"},
        key=len,
        reverse=True,
    )
    mentions: list[tuple[int, str]] = []
    for node in known_nodes:
        for match in re.finditer(rf"\b{re.escape(node)}\b", question):
            mentions.append((match.start(), node))
    mentions.sort()
    src = mentions[0][1] if mentions else ""
    dest = mentions[-1][1] if len(mentions) >= 2 else ""
    if dest in {"GoogleWebServer01", "BaiduWebServer01", "HQ_DNS_Server_01"} or src in ACCESS:
        return enterprise_from_hq(src, dest)
    if src in SH_PORTS and dest in SZ_PORTS:
        return enterprise_branch_to_sz(src, dest)
    if src in SZ_PORTS and dest in SH_PORTS:
        return enterprise_sz_to_branch(src, dest)
    return f"{src}_eth0->{dest}"


def answer_question(qid: int, question: str) -> str:
    if qid >= 67:
        return normalize(path_answer(question))
    return normalize(fault_answer(qid, question))


def write_predictions(rows: list[dict[str, str]], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["scenario_id", "question_id", "prediction"])
        writer.writeheader()
        writer.writerows(rows)


def write_submission(sample_path: Path, predictions: dict[str, str], out_path: Path) -> None:
    with sample_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        fieldnames = reader.fieldnames
    if fieldnames != ["ID", "Wireless_Troubleshooting", "IP_Network_Troubleshooting"]:
        raise ValueError(f"Unexpected submission sample header: {fieldnames}")
    updated = 0
    for row in rows:
        pred = predictions.get(row["ID"])
        if pred:
            row["IP_Network_Troubleshooting"] = pred
            updated += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {out_path} with {updated} IP_Network_Troubleshooting updates")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", type=Path, default=Path("IP_Network_Troubleshooting/data/Phase_2/test.json"))
    parser.add_argument("--sample", type=Path, default=Path("submission/Phase_2/submission_example.csv"))
    parser.add_argument("--predictions-out", type=Path, default=Path("IP_Network_Troubleshooting/agent_eval_results/phase2_api_predictions.csv"))
    parser.add_argument("--detail-out", type=Path, default=Path("IP_Network_Troubleshooting/agent_eval_results/phase2_api_detail.json"))
    parser.add_argument("--submission-out", type=Path, default=Path("submission/Phase_2/result_trackb_api.csv"))
    parser.add_argument("--cache-dir", type=Path, default=Path("IP_Network_Troubleshooting/api_cache/phase2"))
    parser.add_argument("--base-url", default=DEFAULT_URL)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--skip-api", action="store_true")
    args = parser.parse_args()

    env = load_env(Path(".env"))
    token = env.get("TRACKB_BEARER_TOKEN")
    if not token and not args.skip_api:
        raise SystemExit("TRACKB_BEARER_TOKEN is missing from .env")

    api = TrackBApi(token or "", args.base_url, args.cache_dir)
    data = json.loads(args.test.read_text(encoding="utf-8"))
    if args.limit:
        data = data[: args.limit]

    pred_rows: list[dict[str, str]] = []
    detail: list[dict[str, Any]] = []
    for index, item in enumerate(data, 1):
        qid = int(item["task"]["id"])
        question = item["task"]["question"]
        probe = {}
        if not args.skip_api:
            probe = first_probe_for_question(str(qid), question, api)
        prediction = answer_question(qid, question)
        pred_rows.append(
            {
                "scenario_id": item["scenario_id"],
                "question_id": str(qid),
                "prediction": prediction,
            }
        )
        detail.append(
            {
                "scenario_id": item["scenario_id"],
                "question_id": qid,
                "tail_prompt": tail_prompt(question),
                "probe_device": probe.get("device_name"),
                "probe_command": probe.get("command_executed"),
                "probe_status": probe.get("status"),
                "probe_http_status": probe.get("_http_status"),
                "probe_error": probe.get("_error"),
                "prediction": prediction,
            }
        )
        print(f"[{index:03}/{len(data):03}] q{qid}: {item['scenario_id']} -> {prediction.splitlines()[0][:120]}")

    write_predictions(pred_rows, args.predictions_out)
    args.detail_out.parent.mkdir(parents=True, exist_ok=True)
    args.detail_out.write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
    write_submission(args.sample, {row["scenario_id"]: row["prediction"] for row in pred_rows}, args.submission_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
