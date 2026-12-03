#!/usr/bin/env python3
"""
predict_diagnostic.py - Interactive Wi-Fi link doctor.

Give it a few measurements (RSSI, channel busy %, retry rate, TCP retransmits...)
and it tells you:
  1. the PREDICTED throughput (regression model),
  2. the most likely ROOT CAUSE (classification model) with confidence,
  3. the evidence behind it (plain rules you can explain), and
  4. ACTIONABLE tuning advice.

Three ways to use it (run from the project root):

    python src/predict_diagnostic.py                      # interactive menu
    python src/predict_diagnostic.py --case weak          # built-in test case
    python src/predict_diagnostic.py --rssi -78 --util 20 --retry 18 --retrans 20 --band 5

    python src/predict_diagnostic.py --list-cases

If the models are missing, they are trained automatically first.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import joblib
import pandas as pd

from collect_metrics import FEATURE_COLUMNS, ROOT

REG_PATH = ROOT / "models" / "throughput_regressor.joblib"
CLF_PATH = ROOT / "models" / "link_status_classifier.joblib"

# --------------------------------------------------------------------------
# Built-in test cases (great for demos / interviews)
# --------------------------------------------------------------------------
TEST_CASES = {
    "healthy": dict(desc="Same room as the AP, quiet channel",
                    rssi=-52, noise=-95, util=15, retry=2.5, retrans=3, band=5.0),
    "weak": dict(desc="Far from the AP, two walls away",
                 rssi=-82, noise=-95, util=20, retry=22, retrans=18, band=5.0),
    "interference": dict(desc="Apartment block, many neighbours on the same 2.4 GHz channel",
                         rssi=-58, noise=-82, util=85, retry=24, retrans=25, band=2.4),
    "congestion": dict(desc="Good radio, but a big upload is flooding the queue",
                       rssi=-55, noise=-95, util=30, retry=4, retrans=170, band=5.0, rtt=140),
    "edge": dict(desc="Borderline: fair signal and a fairly busy channel",
                 rssi=-69, noise=-93, util=48, retry=12, retrans=14, band=2.4),
}

# --------------------------------------------------------------------------
# Advice per diagnosis
# --------------------------------------------------------------------------
ADVICE = {
    "Healthy": [
        "Nothing to fix - keep this as your baseline and re-test after any change.",
        "Keep WPA2/WPA3 on and firmware updated; monitor retry rate over time.",
    ],
    "Weak_Signal": [
        "Move the AP closer / reduce walls, or add an AP so clients see about -65 dBm or better.",
        "Use 5 GHz close to the AP (faster) and 2.4 GHz only for range; avoid very low TX-power settings.",
        "Raise the minimum (basic) data rate so far-away clients roam instead of clinging to the AP.",
        "Re-aim/upgrade antennas; check for metal, mirrors and microwave ovens near the path.",
    ],
    "Co_Channel_Interference": [
        "Scan neighbours and pick the least-crowded channel. On 2.4 GHz use ONLY 1, 6 or 11.",
        "Move capable devices to 5 GHz (many more clean channels); use 20 MHz width on 2.4 GHz.",
        "Lower AP transmit power a little so you stop shouting over your neighbours.",
        "Enable band steering / airtime fairness if your AP supports them.",
    ],
    "TCP_Congestion": [
        "The radio is fine - look at the queue: find the heavy talker (backups, updates, video).",
        "Enable QoS / SQM (fq_codel / CAKE) to fight bufferbloat; check uplink/WAN bandwidth.",
        "Check the wired side: duplex mismatch, bad cable, overloaded switch port or router CPU.",
        "Confirm with Wireshark: filter tcp.analysis.retransmission and look at who is sending.",
    ],
}


def ask_models():
    """Load models; train them automatically if they do not exist yet."""
    if not (REG_PATH.exists() and CLF_PATH.exists()):
        print("[INFO] Trained models not found - training them now (takes a few seconds)...\n")
        import train_model

        train_model.main([])
        print()
    return joblib.load(REG_PATH), joblib.load(CLF_PATH)


def build_row(m: dict) -> pd.DataFrame:
    """Turn user inputs into the exact feature table the models expect."""
    rssi, noise = m["rssi"], m["noise"]
    util, retry = m["util"], m["retry"]
    # If RTT / loss are unknown, estimate them from the other numbers (same
    # relationships the synthetic generator uses) so the model still gets input.
    rtt = m.get("rtt")
    if rtt is None:
        rtt = 4.0 + retry * 0.6 + util * 0.15
    loss = m.get("loss")
    if loss is None:
        loss = 0.05 + retry * 0.04
    row = {
        "band_ghz": m["band"],
        "rssi_dbm": rssi,
        "noise_floor_dbm": noise,
        "snr_db": rssi - noise,
        "channel_utilization_pct": util,
        "retry_rate_pct": retry,
        "tcp_retransmits": m["retrans"],
        "rtt_ms": rtt,
        "packet_loss_pct": loss,
    }
    return pd.DataFrame([row])[FEATURE_COLUMNS]


def evidence(row: pd.Series) -> list[str]:
    """Plain-English observations based on common Wi-Fi rules of thumb."""
    out = []
    rssi, snr = row["rssi_dbm"], row["snr_db"]
    if rssi >= -65:
        out.append(f"RSSI {rssi:.0f} dBm is good (-65 dBm or stronger).")
    elif rssi >= -72:
        out.append(f"RSSI {rssi:.0f} dBm is fair - getting marginal.")
    else:
        out.append(f"RSSI {rssi:.0f} dBm is WEAK (below -72 dBm): low modulation rates.")
    if snr >= 25:
        out.append(f"SNR {snr:.0f} dB is healthy (25+ dB supports fast rates).")
    elif snr >= 15:
        out.append(f"SNR {snr:.0f} dB is marginal - rate adaptation will step down.")
    else:
        out.append(f"SNR {snr:.0f} dB is POOR (below 15 dB): expect many bad frames.")
    util = row["channel_utilization_pct"]
    if util >= 60:
        out.append(f"Channel is {util:.0f}% busy - heavy contention/interference.")
    elif util >= 40:
        out.append(f"Channel is {util:.0f}% busy - moderately loaded.")
    retry = row["retry_rate_pct"]
    if retry >= 20:
        out.append(f"802.11 retry rate {retry:.1f}% is HIGH (over 20%): lots of wasted airtime.")
    elif retry >= 10:
        out.append(f"802.11 retry rate {retry:.1f}% is elevated (over 10%).")
    else:
        out.append(f"802.11 retry rate {retry:.1f}% is fine (under 10%).")
    if row["tcp_retransmits"] >= 50:
        out.append(f"{row['tcp_retransmits']:.0f} TCP retransmits is a lot - transport is struggling.")
    if row["rtt_ms"] >= 100:
        out.append(f"RTT {row['rtt_ms']:.0f} ms is high - queuing delay (bufferbloat) likely.")
    if row["packet_loss_pct"] >= 1.0:
        out.append(f"Packet loss {row['packet_loss_pct']:.2f}% is noticeable (1%+ hurts TCP).")
    return out


def extra_tips(m: dict, status: str) -> list[str]:
    tips = []
    if m["band"] == 2.4 and status in ("Co_Channel_Interference", "Weak_Signal"):
        tips.append("You are on 2.4 GHz: if your devices support it, 5 GHz is usually the biggest single win.")
    if m["band"] == 2.4 and m["util"] >= 60:
        tips.append("Check your 2.4 GHz channel is exactly 1, 6 or 11 - overlapping channels (2-5, 7-10) are the worst case.")
    if m["rssi"] - m["noise"] < 15 and status != "Weak_Signal":
        tips.append("SNR is low even though the label differs - the noise floor may be high (interference source nearby).")
    return tips


def diagnose(m: dict, reg, clf) -> None:
    X = build_row(m)
    tput = float(reg.predict(X)[0])
    probs = clf.predict_proba(X)[0]
    ranked = sorted(zip(clf.classes_, probs), key=lambda p: p[1], reverse=True)
    status, conf = ranked[0]

    print("\n" + "=" * 62)
    print(f"  Predicted throughput : {tput:7.1f} Mbps")
    print(f"  Diagnosis            : {status.replace('_', ' ')}  (confidence {conf*100:.0f}%)")
    print("=" * 62)
    print("Model's probabilities:")
    for name, p in ranked:
        bar = "#" * int(round(p * 30))
        print(f"  {name:<24} {p*100:5.1f}%  {bar}")
    if conf < 0.6:
        print("\n  Note: confidence is low - this looks like a MIXED/borderline case.")
        print("  Fix the top two causes in order and re-test.")

    print("\nEvidence (rules of thumb):")
    for line in evidence(X.iloc[0]):
        print("  - " + line)

    print("\nWhat to do:")
    for line in ADVICE.get(status, []) + extra_tips(m, status):
        print("  * " + line)
    print()


# --------------------------------------------------------------------------
# Input helpers
# --------------------------------------------------------------------------
def prompt_number(label: str, default, lo: float, hi: float, optional: bool = False):
    """Ask for a number; Enter accepts the default; re-asks on bad input."""
    suffix = f"[{default}]" if default is not None else "[auto]"
    while True:
        raw = input(f"  {label} {suffix}: ").strip()
        if raw == "":
            return default
        try:
            value = float(raw)
        except ValueError:
            print("    Please type a number (or press Enter for the default).")
            continue
        if not lo <= value <= hi:
            print(f"    Please enter a value between {lo} and {hi}.")
            continue
        return value


def interactive_inputs() -> dict:
    print("\nEnter measurements (press Enter to accept the value in brackets).")
    band = prompt_number("Band in GHz (2.4 or 5)", 5.0, 2.4, 5.0)
    band = 2.4 if band < 3 else 5.0
    return {
        "band": band,
        "rssi": prompt_number("RSSI dBm (e.g. -55 strong, -80 weak)", -60, -100, -20),
        "noise": prompt_number("Noise floor dBm", -95, -110, -60),
        "util": prompt_number("Channel utilization %", 20, 0, 100),
        "retry": prompt_number("802.11 retry rate %", 5, 0, 80),
        "retrans": prompt_number("TCP retransmits during a ~10 s test", 5, 0, 2000),
        "rtt": prompt_number("RTT ms (Enter = estimate)", None, 0.1, 5000),
        "loss": prompt_number("Packet loss % (Enter = estimate)", None, 0, 100),
    }


def menu(reg, clf) -> None:
    names = list(TEST_CASES)
    while True:
        print("\n--- Wireless Link Doctor ---")
        for i, name in enumerate(names, 1):
            print(f"  {i}) Test case: {name:<13} - {TEST_CASES[name]['desc']}")
        print("  m) Enter my own measurements")
        print("  q) Quit")
        choice = input("Choose: ").strip().lower()
        if choice in ("q", "quit", "exit"):
            print("Bye!")
            return
        if choice == "m":
            diagnose(interactive_inputs(), reg, clf)
        elif choice.isdigit() and 1 <= int(choice) <= len(names):
            case = dict(TEST_CASES[names[int(choice) - 1]])
            case.pop("desc")
            print("\nInputs:", ", ".join(f"{k}={v}" for k, v in case.items()))
            diagnose(case, reg, clf)
        else:
            print("Please choose a number from the menu, m, or q.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Predict throughput and diagnose a Wi-Fi link.")
    ap.add_argument("--case", choices=list(TEST_CASES), help="run a built-in test case")
    ap.add_argument("--list-cases", action="store_true", help="show the built-in cases")
    ap.add_argument("--rssi", type=float)
    ap.add_argument("--noise", type=float, default=-95)
    ap.add_argument("--util", type=float, default=20, help="channel utilization %%")
    ap.add_argument("--retry", type=float, default=5, help="802.11 retry rate %%")
    ap.add_argument("--retrans", type=float, default=5, help="TCP retransmits")
    ap.add_argument("--rtt", type=float, default=None, help="RTT ms (optional)")
    ap.add_argument("--loss", type=float, default=None, help="packet loss %% (optional)")
    ap.add_argument("--band", type=float, choices=[2.4, 5.0], default=5.0)
    args = ap.parse_args(argv)

    if args.list_cases:
        for name, case in TEST_CASES.items():
            print(f"{name:<13} {case['desc']}")
        return 0

    reg, clf = ask_models()

    if args.case:
        case = dict(TEST_CASES[args.case])
        print(f"Test case '{args.case}': {case.pop('desc')}")
        print("Inputs:", ", ".join(f"{k}={v}" for k, v in case.items()))
        diagnose(case, reg, clf)
        return 0
    if args.rssi is not None:
        diagnose(
            dict(rssi=args.rssi, noise=args.noise, util=args.util, retry=args.retry,
                 retrans=args.retrans, rtt=args.rtt, loss=args.loss, band=args.band),
            reg, clf,
        )
        return 0

    try:
        menu(reg, clf)
    except (EOFError, KeyboardInterrupt):
        print("\nBye!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
