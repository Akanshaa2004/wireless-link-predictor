#!/usr/bin/env python3
"""
collect_metrics.py - Get wireless data into one tidy CSV.

Three jobs (each is a sub-command):

  1) synthetic   Generate a realistic, reproducible benchmark dataset
                 (works with NO hardware, NO iperf3, NO tshark).
  2) iperf       Run a real iperf3 test against a server. If iperf3 is not
                 installed or no server is listening, it falls back to a
                 clearly-labelled SIMULATION so the pipeline never breaks.
  3) parse-csv   Turn a Wireshark/TShark CSV export (or a Wi-Fi scan CSV)
                 into per-second metrics / per-channel summaries.

Quick start (run from the project root, any OS):

    python src/collect_metrics.py                      # = synthetic dataset
    python src/collect_metrics.py synthetic --rows 4000 --seed 7
    python src/collect_metrics.py iperf --server 192.168.1.20 --duration 10
    python src/collect_metrics.py parse-csv wireshark/sample_tshark_export.csv
    python src/collect_metrics.py parse-csv data/sample/sample_wifi_scan.csv --kind scan

To start an iperf3 server (on the OTHER machine, or a second terminal):

    iperf3 -s            # listens on TCP/UDP port 5201

Only needs: numpy, pandas (plus the Python standard library).
"""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------
# Paths and shared constants (train_model.py / predict_diagnostic.py import these)
# --------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "data" / "sample"
DEFAULT_DATASET = SAMPLE_DIR / "wireless_dataset.csv"
LIVE_CSV = SAMPLE_DIR / "live_measurements.csv"

# The classes the diagnosis model can output (the "root cause").
SCENARIOS = ["Healthy", "Weak_Signal", "Co_Channel_Interference", "TCP_Congestion"]

# Inputs (features) the ML models learn from.
FEATURE_COLUMNS = [
    "band_ghz",                 # 2.4 or 5.0
    "rssi_dbm",                 # how loudly we hear the AP (e.g. -55)
    "noise_floor_dbm",          # background radio noise (e.g. -95)
    "snr_db",                   # rssi - noise  ("loudness above the noise")
    "channel_utilization_pct",  # how busy the channel is (airtime in use)
    "retry_rate_pct",           # % of 802.11 frames that had to be re-sent
    "tcp_retransmits",          # TCP segments re-sent during the test
    "rtt_ms",                   # round-trip time
    "packet_loss_pct",          # end-to-end packet loss
]

# Full column order of the dataset CSV.
DATASET_COLUMNS = (
    ["sample_id", "channel"] + FEATURE_COLUMNS + ["throughput_mbps", "link_status"]
)


# --------------------------------------------------------------------------
# 1) SYNTHETIC DATA GENERATOR
# --------------------------------------------------------------------------
def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def _make_scenario(rng: np.random.Generator, n: int, scenario: str) -> pd.DataFrame:
    """
    Build n rows for one scenario.

    Design idea (this is the part to explain in interviews):
      * We choose the ROOT CAUSE drivers per scenario (signal, noise, busy
        channel, TCP trouble).
      * Everything else (retry rate, RTT, loss, retransmits, throughput) is
        DERIVED from those drivers with simple, physically-sensible formulas
        plus random noise. So the data "behaves" like real Wi-Fi:
        low SNR -> more retries -> more delay/loss -> lower throughput.
    """
    band = rng.choice([2.4, 5.0], size=n, p=[0.35, 0.65])
    noise = -95.0 + rng.normal(0, 1.5, n)  # ambient noise floor
    queue_ms = np.zeros(n)                 # extra queuing delay (congestion)
    tcp_extra = np.zeros(n)                # extra TCP retransmits (congestion)

    if scenario == "Healthy":
        rssi = np.clip(rng.normal(-56, 7, n), -72, -35)
        util = rng.uniform(3, 35, n)
    elif scenario == "Weak_Signal":  # far from AP / walls -> high path loss
        rssi = rng.uniform(-92, -70, n)
        util = rng.uniform(3, 40, n)
    elif scenario == "Co_Channel_Interference":  # neighbours on same channel
        rssi = np.clip(rng.normal(-58, 8, n), -75, -40)
        noise = noise + rng.uniform(8, 17, n)    # interference lifts noise floor
        util = rng.uniform(55, 95, n)
    elif scenario == "TCP_Congestion":  # radio is fine, queues/transport are not
        rssi = np.clip(rng.normal(-56, 7, n), -70, -38)
        util = rng.uniform(10, 50, n)
        queue_ms = rng.uniform(40, 220, n)
        tcp_extra = rng.uniform(30, 260, n)
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    # Real tools report whole dBm, so round like real tools do.
    rssi = np.round(rssi)
    noise = np.round(noise)
    snr = rssi - noise

    # --- Derived 802.11 + transport behaviour ---
    retry = (
        2.0
        + np.clip(25 - snr, 0, None) * 1.1      # low SNR -> corrupted frames
        + np.clip(util - 40, 0, None) * 0.35    # busy air -> collisions
        + rng.normal(0, 1.5, n)
    )
    retry = np.clip(retry, 0.2, 60.0)

    rtt = 4.0 + retry * 0.6 + util * 0.15 + queue_ms + rng.exponential(2.0, n)
    loss = (
        0.05
        + retry * 0.04
        + (tcp_extra / 260.0) * rng.uniform(0.3, 3.0, n)
        + rng.normal(0, 0.05, n)
    )
    loss = np.clip(loss, 0.0, 15.0)
    retrans = rng.poisson(1.0 + retry * 0.8 + tcp_extra)

    # --- Throughput model ---
    max_phy = np.where(band == 5.0, 300.0, 72.0)  # Mbps, ~2x2 11ac vs 1x1 11n
    phy_rate = max_phy * _sigmoid((snr - 18.0) / 5.0)   # rate adaptation vs SNR
    mac_eff = 0.65                                       # protocol overhead
    airtime_free = 1.0 - util / 100.0                    # share of air we get
    retry_factor = (1.0 - retry / 100.0) ** 1.5          # wasted airtime
    tcp_factor = 1.0 / (1.0 + retrans / 80.0)            # TCP backs off
    tput = phy_rate * mac_eff * airtime_free * retry_factor * tcp_factor
    tput = tput * rng.lognormal(0, 0.06, n)
    tput = np.clip(tput, 0.1, None)

    # Channel is informational (not used as an ML feature).
    ch24 = np.array([1, 6, 11])
    ch24_overlap = np.array([2, 3, 4, 5, 7, 8, 9, 10])
    ch5 = np.array([36, 40, 44, 48, 149, 153, 157, 161])
    channel = np.empty(n, dtype=int)
    for i in range(n):
        if band[i] == 5.0:
            channel[i] = rng.choice(ch5)
        elif scenario == "Co_Channel_Interference" and rng.random() < 0.6:
            channel[i] = rng.choice(ch24_overlap)  # messy overlapping channels
        else:
            channel[i] = rng.choice(ch24)

    return pd.DataFrame(
        {
            "channel": channel,
            "band_ghz": band,
            "rssi_dbm": rssi.astype(int),
            "noise_floor_dbm": noise.astype(int),
            "snr_db": snr.astype(int),
            "channel_utilization_pct": np.round(util, 1),
            "retry_rate_pct": np.round(retry, 2),
            "tcp_retransmits": retrans.astype(int),
            "rtt_ms": np.round(rtt, 1),
            "packet_loss_pct": np.round(loss, 2),
            "throughput_mbps": np.round(tput, 2),
            "link_status": scenario,
        }
    )


def generate_dataset(rows: int = 2000, seed: int = 42) -> pd.DataFrame:
    """Return a shuffled, balanced dataset with `rows` rows (same seed = same data)."""
    rng = np.random.default_rng(seed)
    per, extra = divmod(rows, len(SCENARIOS))
    parts = []
    for i, scenario in enumerate(SCENARIOS):
        n = per + (1 if i < extra else 0)
        if n > 0:
            parts.append(_make_scenario(rng, n, scenario))
    df = pd.concat(parts, ignore_index=True)
    df = df.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    df.insert(0, "sample_id", np.arange(1, len(df) + 1))
    return df[DATASET_COLUMNS]


def cmd_synthetic(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = generate_dataset(args.rows, args.seed)
    df.to_csv(out, index=False)
    print(f"[OK] Wrote {len(df)} rows -> {out}")
    print("\nRows per link_status:")
    print(df["link_status"].value_counts().to_string())
    print("\nMean throughput (Mbps) per link_status:")
    print(df.groupby("link_status")["throughput_mbps"].mean().round(1).to_string())
    print("\nNext step: python src/train_model.py")
    return 0


# --------------------------------------------------------------------------
# 2) iPERF3 RUNNER (with graceful fallback to simulation)
# --------------------------------------------------------------------------
IPERF_HELP = """\
iperf3 is not available, so I will use SIMULATION MODE instead.

To run REAL tests:
  1. Install iperf3:
       Windows : download a build from https://iperf.fr/iperf-download.php
                 (unzip, add the folder to PATH)
       Linux   : sudo apt install iperf3
       macOS   : brew install iperf3
  2. On the machine that will be the SERVER run:   iperf3 -s
     (allow it through the firewall; default port is 5201)
  3. On the CLIENT (over Wi-Fi) run this script again with --server <server-ip>
"""


def _server_reachable(host: str, port: int, timeout: float = 2.0) -> bool:
    """Quick TCP connect check so we can fail politely instead of hanging."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _num(value, default=float("nan")):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def run_iperf3(args: argparse.Namespace) -> dict | None:
    """Run one real iperf3 test and return parsed metrics, or None on any problem."""
    exe = shutil.which("iperf3")
    if exe is None:
        print("[WARN] iperf3 executable not found on PATH.")
        return None
    if not _server_reachable(args.server, args.port):
        print(f"[WARN] Nothing is listening on {args.server}:{args.port}.")
        print("       Start a server first with:  iperf3 -s")
        return None

    cmd = [exe, "-c", args.server, "-p", str(args.port), "-t", str(args.duration), "-J"]
    if args.protocol == "udp":
        cmd += ["-u", "-b", args.bitrate]
    if args.reverse:
        cmd.append("-R")
    if args.parallel > 1:
        cmd += ["-P", str(args.parallel)]

    print("[RUN] " + " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=args.duration + 25
        )
    except subprocess.TimeoutExpired:
        print("[WARN] iperf3 timed out.")
        return None
    except OSError as exc:
        print(f"[WARN] Could not start iperf3: {exc}")
        return None

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print("[WARN] iperf3 returned unreadable output:", (proc.stderr or proc.stdout)[:200])
        return None
    if "error" in data:
        print("[WARN] iperf3 error:", data["error"])
        return None

    end = data.get("end", {})
    result = {
        "throughput_mbps": float("nan"),
        "tcp_retransmits": float("nan"),
        "rtt_ms": float("nan"),
        "packet_loss_pct": float("nan"),
        "jitter_ms": float("nan"),
    }
    if args.protocol == "tcp":
        summary = end.get("sum_received") or end.get("sum_sent") or {}
        result["throughput_mbps"] = _num(summary.get("bits_per_second")) / 1e6
        # Retransmit counts exist on Linux; macOS/Windows builds often omit them.
        result["tcp_retransmits"] = _num(end.get("sum_sent", {}).get("retransmits"), 0.0)
        streams = end.get("streams") or []
        if streams:
            rtt_us = streams[0].get("sender", {}).get("mean_rtt")
            if rtt_us is not None:
                result["rtt_ms"] = _num(rtt_us) / 1000.0
    else:
        summary = end.get("sum", {})
        result["throughput_mbps"] = _num(summary.get("bits_per_second")) / 1e6
        result["packet_loss_pct"] = _num(summary.get("lost_percent"))
        result["jitter_ms"] = _num(summary.get("jitter_ms"))
    return result


def simulate_measurement(scenario: str, seed: int | None) -> dict:
    """Make ONE believable measurement (used when real iperf3 is unavailable)."""
    rng = np.random.default_rng(seed)
    row = _make_scenario(rng, 1, scenario).iloc[0]
    return {
        "throughput_mbps": float(row["throughput_mbps"]),
        "tcp_retransmits": float(row["tcp_retransmits"]),
        "rtt_ms": float(row["rtt_ms"]),
        "packet_loss_pct": float(row["packet_loss_pct"]),
        "jitter_ms": round(float(row["rtt_ms"]) * 0.1, 2),
        "_wifi": {
            "band_ghz": float(row["band_ghz"]),
            "channel": int(row["channel"]),
            "rssi_dbm": int(row["rssi_dbm"]),
            "noise_floor_dbm": int(row["noise_floor_dbm"]),
            "snr_db": int(row["snr_db"]),
            "channel_utilization_pct": float(row["channel_utilization_pct"]),
            "retry_rate_pct": float(row["retry_rate_pct"]),
        },
    }


LIVE_COLUMNS = [
    "timestamp", "mode", "protocol", "server", "duration_s", "band_ghz", "channel",
    "rssi_dbm", "noise_floor_dbm", "snr_db", "channel_utilization_pct",
    "retry_rate_pct", "tcp_retransmits", "rtt_ms", "packet_loss_pct", "jitter_ms",
    "throughput_mbps", "link_status",
]


def cmd_iperf(args: argparse.Namespace) -> int:
    result = None if args.force_sim else run_iperf3(args)
    wifi: dict = {}
    label = args.label
    if result is None:
        if not args.force_sim:
            print(IPERF_HELP)
        mode = "simulation"
        result = simulate_measurement(args.sim_scenario, args.seed)
        wifi = result.pop("_wifi")
        label = label or args.sim_scenario
        print(f"[SIM] Simulated a '{args.sim_scenario}' measurement (NOT real data).")
    else:
        mode = "iperf3"
        # Real iperf3 cannot see Wi-Fi radio details; take them from your flags
        # (read them from your OS Wi-Fi tool or a scan) or leave blank.
        wifi = {
            "band_ghz": args.band, "channel": args.channel, "rssi_dbm": args.rssi,
            "noise_floor_dbm": args.noise, "channel_utilization_pct": args.util,
            "retry_rate_pct": args.retry,
        }
        if args.rssi is not None and args.noise is not None:
            wifi["snr_db"] = args.rssi - args.noise

    row = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "protocol": args.protocol,
        "server": args.server,
        "duration_s": args.duration,
        **wifi,
        **{k: v for k, v in result.items()},
        "link_status": label or "",
    }
    LIVE_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not LIVE_CSV.exists()
    pd.DataFrame([row]).reindex(columns=LIVE_COLUMNS).to_csv(
        LIVE_CSV, mode="a", header=new_file, index=False
    )

    print("\nMeasurement:")
    for key in ("mode", "protocol", "throughput_mbps", "tcp_retransmits", "rtt_ms",
                "packet_loss_pct", "jitter_ms"):
        value = row.get(key)
        if isinstance(value, float):
            value = round(value, 2)
        print(f"  {key:<18} {value}")
    print(f"\n[OK] Appended to {LIVE_CSV}")
    return 0


# --------------------------------------------------------------------------
# 3) CSV PARSERS (Wireshark / TShark export, Wi-Fi scan)
# --------------------------------------------------------------------------
# Column-name aliases: TShark field names differ between Wireshark versions.
ALIASES = {
    "time": ["frame.time_relative", "Time", "time"],
    "length": ["frame.len", "Length", "length"],
    "info": ["Info", "info"],
    "retry": ["wlan.fc.retry", "wlan.flags.retry", "Retry"],
    "rssi": ["radiotap.dbm_antsignal", "wlan_radio.signal_dbm", "wlan_radio.signal.dbm"],
    "noise": ["radiotap.dbm_antnoise", "wlan_radio.noise_dbm", "wlan_radio.noise.dbm"],
    "retrans": ["tcp.analysis.retransmission"],
    "dupack": ["tcp.analysis.duplicate_ack"],
    "ack_rtt": ["tcp.analysis.ack_rtt"],
    "scan_channel": ["channel", "Channel", "chan"],
    "scan_signal": ["signal_dbm", "rssi_dbm", "rssi", "signal", "Signal"],
}


def _find_col(df: pd.DataFrame, key: str) -> str | None:
    for name in ALIASES[key]:
        if name in df.columns:
            return name
    return None


def _present(series: pd.Series) -> pd.Series:
    """True where a TShark 'flag' field is set (handles 1/True/Yes/any text)."""
    s = series.astype(str).str.strip().str.lower()
    return ~s.isin(["", "0", "false", "no", "nan", "none"])


def _first_number(series: pd.Series) -> pd.Series:
    """TShark can emit 'a,b,c' for multi-antenna fields; keep the first number."""
    return pd.to_numeric(series.astype(str).str.split(",").str[0], errors="coerce")


def parse_wireshark(path: Path, window: float) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    time_col = _find_col(df, "time")
    if time_col is None:
        raise ValueError(
            "No time column found. Export with the field frame.time_relative, or in "
            "Wireshark GUI use View > Time Display Format > Seconds Since Beginning of Capture."
        )
    t = pd.to_numeric(df[time_col], errors="coerce")
    if t.isna().all():
        raise ValueError(
            f"Column '{time_col}' is not numeric. Set Wireshark's time format to "
            "'Seconds Since Beginning of Capture' and export again."
        )
    keep = t.notna()
    df, t = df[keep].copy(), t[keep]

    len_col = _find_col(df, "length")
    length = pd.to_numeric(df[len_col], errors="coerce").fillna(0) if len_col else 0.0

    info_col = _find_col(df, "info")
    info = df[info_col].astype(str) if info_col else pd.Series("", index=df.index)

    rt_col, dup_col = _find_col(df, "retrans"), _find_col(df, "dupack")
    is_retrans = _present(df[rt_col]) if rt_col else info.str.contains("Retransmission", case=False)
    is_dupack = _present(df[dup_col]) if dup_col else info.str.contains("Dup ACK", case=False)

    retry_col = _find_col(df, "retry")
    if retry_col:
        has_wlan = df[retry_col].astype(str).str.strip() != ""
        is_retry = _present(df[retry_col]) & has_wlan
    else:
        has_wlan = pd.Series(False, index=df.index)
        is_retry = pd.Series(False, index=df.index)

    rssi_col, noise_col, rtt_col = _find_col(df, "rssi"), _find_col(df, "noise"), _find_col(df, "ack_rtt")
    work = pd.DataFrame(
        {
            "win": np.floor(t / window).astype(int),
            "bytes": length,
            "retrans": is_retrans.astype(int),
            "dupack": is_dupack.astype(int),
            "wlan": has_wlan.astype(int),
            "retry": is_retry.astype(int),
            "rssi": _first_number(df[rssi_col]) if rssi_col else np.nan,
            "noise": _first_number(df[noise_col]) if noise_col else np.nan,
            "rtt": (_first_number(df[rtt_col]) * 1000.0) if rtt_col else np.nan,
        }
    )
    g = work.groupby("win")
    out = pd.DataFrame(
        {
            "window_start_s": g.size().index * window,
            "frames": g.size().values,
            "throughput_mbps": g["bytes"].sum().values * 8 / window / 1e6,
            "retry_rate_pct": np.where(
                g["wlan"].sum().values > 0,
                g["retry"].sum().values / np.maximum(g["wlan"].sum().values, 1) * 100,
                np.nan,
            ),
            "tcp_retransmits": g["retrans"].sum().values,
            "dup_acks": g["dupack"].sum().values,
            "rssi_dbm": g["rssi"].mean().values,
            "noise_floor_dbm": g["noise"].mean().values,
            "rtt_ms": g["rtt"].mean().values,
        }
    )
    out["snr_db"] = out["rssi_dbm"] - out["noise_floor_dbm"]
    return out.round(2)


def parse_scan(path: Path) -> pd.DataFrame:
    """Summarise a Wi-Fi scan (one row per AP) into per-channel crowding."""
    df = pd.read_csv(path, encoding="utf-8-sig")
    ch_col, sig_col = _find_col(df, "scan_channel"), _find_col(df, "scan_signal")
    if ch_col is None or sig_col is None:
        raise ValueError(
            "Scan CSV needs a channel column and a signal column "
            "(e.g. channel, signal_dbm). Found: " + ", ".join(df.columns)
        )
    ch = pd.to_numeric(df[ch_col], errors="coerce")
    sig = pd.to_numeric(df[sig_col], errors="coerce")
    ok = ch.notna() & sig.notna()
    ch, sig = ch[ok].astype(int), sig[ok].astype(float)
    if (sig > 0).any():  # Windows 'netsh' shows signal as 0-100 %
        print("[INFO] Signal looks like percent; converting with dBm = pct/2 - 100.")
        sig = np.where(sig > 0, sig / 2.0 - 100.0, sig)
        sig = pd.Series(sig, index=ch.index)

    scan = pd.DataFrame({"channel": ch, "rssi_dbm": sig})
    summary = (
        scan.groupby("channel")["rssi_dbm"]
        .agg(ap_count="count", strongest_rssi_dbm="max", mean_rssi_dbm="mean")
        .round(1)
        .reset_index()
    )

    # 2.4 GHz overlap score for the three classic non-overlapping channels.
    # Each neighbour adds interference power (mW), weighted by how far away its
    # channel is: same channel = 1.0, 1 apart = 0.8 ... 5+ apart = 0.
    print("\n2.4 GHz crowding score (lower = better; 1/6/11 are non-overlapping):")
    scores = {}
    for candidate in (1, 6, 11):
        total = 0.0
        for c, s in zip(scan["channel"], scan["rssi_dbm"]):
            if c <= 14:
                weight = max(0.0, 1.0 - abs(c - candidate) / 5.0)
                total += weight * 10 ** (s / 10.0) * 1e9  # scaled for readability
        scores[candidate] = total
        print(f"  channel {candidate:>2}: {total:10.2f}")
    best = min(scores, key=scores.get)
    print(f"  -> Least crowded of 1/6/11 for your 2.4 GHz AP: channel {best}")
    return summary


def cmd_parse_csv(args: argparse.Namespace) -> int:
    src = Path(args.input)
    if not src.exists():
        print(f"[ERROR] File not found: {src}")
        print("        Export one first (see wireshark/tshark_commands.md) or use the bundled sample.")
        return 1
    try:
        if args.kind == "scan":
            out = Path(args.out) if args.out else SAMPLE_DIR / "wifi_scan_summary.csv"
            result = parse_scan(src)
        else:
            out = Path(args.out) if args.out else SAMPLE_DIR / "wireshark_windows.csv"
            result = parse_wireshark(src, args.window)
    except (ValueError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        print(f"[ERROR] Could not parse {src}: {exc}")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(out, index=False)
    print(f"\n[OK] Wrote {len(result)} rows -> {out}\n")
    print(result.head(10).to_string(index=False))
    return 0


# --------------------------------------------------------------------------
# Command-line interface
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Collect wireless metrics: synthetic data, iperf3 tests, CSV parsing."
    )
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("synthetic", help="generate the synthetic benchmark dataset")
    s.add_argument("--rows", type=int, default=2000, help="number of rows (default 2000)")
    s.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    s.add_argument("--out", default=str(DEFAULT_DATASET), help="output CSV path")
    s.set_defaults(func=cmd_synthetic)

    i = sub.add_parser("iperf", help="run an iperf3 test (falls back to simulation)")
    i.add_argument("--server", default="127.0.0.1", help="iperf3 server IP (default 127.0.0.1)")
    i.add_argument("--port", type=int, default=5201)
    i.add_argument("--duration", type=int, default=5, help="seconds (default 5)")
    i.add_argument("--protocol", choices=["tcp", "udp"], default="tcp")
    i.add_argument("--bitrate", default="50M", help="UDP target rate, e.g. 50M")
    i.add_argument("--reverse", action="store_true", help="server sends (download test)")
    i.add_argument("--parallel", type=int, default=1, help="parallel streams (-P)")
    i.add_argument("--force-sim", action="store_true", help="skip iperf3, simulate")
    i.add_argument("--sim-scenario", choices=SCENARIOS, default="Healthy")
    i.add_argument("--seed", type=int, default=None, help="seed for simulation mode")
    # Optional Wi-Fi details you read from your OS tools, stored alongside the result.
    i.add_argument("--rssi", type=int, help="your RSSI in dBm, e.g. -62")
    i.add_argument("--noise", type=int, help="noise floor in dBm, e.g. -95")
    i.add_argument("--util", type=float, help="channel utilization %%")
    i.add_argument("--retry", type=float, help="802.11 retry rate %%")
    i.add_argument("--band", type=float, choices=[2.4, 5.0], help="Wi-Fi band in GHz")
    i.add_argument("--channel", type=int, help="Wi-Fi channel number")
    i.add_argument("--label", choices=SCENARIOS, help="true cause, if you know it")
    i.set_defaults(func=cmd_iperf)

    c = sub.add_parser("parse-csv", help="parse a Wireshark/TShark or Wi-Fi scan CSV")
    c.add_argument("input", help="path to the CSV file")
    c.add_argument("--kind", choices=["wireshark", "scan"], default="wireshark")
    c.add_argument("--window", type=float, default=1.0, help="seconds per row (default 1)")
    c.add_argument("--out", default=None, help="output CSV path")
    c.set_defaults(func=cmd_parse_csv)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:  # plain `python src/collect_metrics.py`
        args = parser.parse_args(["synthetic"])
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
