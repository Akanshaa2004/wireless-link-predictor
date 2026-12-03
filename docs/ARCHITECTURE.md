# Architecture and how it works (no jargon version)

## 1. The one analogy that explains Wi-Fi

Imagine a crowded room where you talk to a friend (the access point).

| Wi-Fi term | In the room |
|---|---|
| **RSSI** (dBm, e.g. -55) | How *loud* your friend sounds to you. Closer to 0 = louder. -50 is great, -70 is okay, -80 is a whisper. |
| **Noise floor** (dBm, e.g. -95) | Background chatter and hum. |
| **SNR** (dB) = RSSI - noise | How much louder your friend is than the chatter. **This, not RSSI alone, decides speed.** |
| **Channel interference** | Other people talking *at the same time on your channel*. You must wait or talk over each other. |
| **Channel utilization** | The fraction of time the room is already busy. |
| **802.11 retry** | "Sorry, say that again?" - the receiver never confirmed (ACK), so the radio re-sends the frame. |
| **TCP** | Registered mail: every piece is confirmed; lost pieces are re-sent and the sender slows down. |
| **UDP** | Shouting announcements: no confirmation, so loss shows up directly (great for measuring raw loss/jitter). |

## 2. The cause-and-effect chain (the heart of the project)

```
weak signal / high noise / busy channel
        │
        ▼
low SNR  ──> radio picks a slower modulation (rate adaptation) ──> fewer Mbps per second of airtime
        │
        ▼
corrupted frames ──> no ACK ──> 802.11 RETRY ──> airtime wasted, extra delay (RTT up)
        │
        ▼
if retries are exhausted or queues overflow ──> packet LOSS ──> TCP RETRANSMISSION
        │
        ▼
TCP shrinks its sending window ──> THROUGHPUT drops
```

Key subtleties worth remembering:

- **802.11 retries hide loss from TCP** (up to the retry limit). So a Wi-Fi problem often shows as *high retry rate + high RTT* before it shows as TCP retransmits.
- **Congestion** (a full queue / bufferbloat) produces many TCP retransmits and high RTT even when RSSI/SNR are excellent. That is how the model tells *radio* problems from *transport* problems.
- **Interference** raises the noise floor and channel utilization; RSSI may look fine while performance is bad. This is why "full bars" can still be slow.
- **2.4 GHz** has only three non-overlapping 20 MHz channels: **1, 6, 11**. Using 2-5 or 7-10 overlaps neighbours (adjacent-channel interference, worse than clean co-channel sharing). **5 GHz** has many more clean channels but less range through walls.

## 3. What each tool does (and does not do)

| Tool | Role | Gives you | Does NOT give you |
|---|---|---|---|
| **Cisco Packet Tracer** | Design and config practice | Topology, SSID/WPA2, DHCP, channel plan, connectivity tests | Real RF behaviour or trustworthy throughput numbers |
| **iPerf3** | Traffic generator | TCP/UDP throughput, TCP retransmits (Linux), loss and jitter (UDP) | Radio details (RSSI, retries) |
| **Wireshark / TShark** | Packet microscope | TCP retransmissions, duplicate ACKs, 802.11 retry bit and RSSI (monitor mode), beacons | Anything about frames it could not hear |
| **Wi-Fi scan (OS tool)** | Neighbourhood survey | RSSI per AP, which channels are crowded | Airtime/retries |
| **Python + scikit-learn** | The brain | Predicts throughput, labels root cause, suggests fixes | Magic: it only knows what the data teaches it |

Workflow: *design in Packet Tracer -> generate load with iPerf3 -> observe with Wireshark/scan -> `collect_metrics.py` merges into a CSV -> `train_model.py` learns -> `predict_diagnostic.py` explains.*

## 4. The ML part in plain words

- **Inputs (features):** band, RSSI, noise floor, SNR, channel utilization %, retry rate %, TCP retransmits, RTT, packet loss %.
- **Model 1 - Random Forest Regressor:** predicts `throughput_mbps`. Scored with **MAE** (average miss in Mbps), **RMSE** (penalises big misses), **R²**.
- **Model 2 - Random Forest Classifier:** predicts `link_status`. Scored with **accuracy**, per-class precision/recall, and a confusion matrix.
- **Why Random Forest?** Handles non-linear relationships (SNR vs rate is an S-curve), needs no feature scaling, gives **feature importances** you can explain, hard to badly misconfigure.
- **Honest evaluation:** stratified 80/20 split plus 5-fold cross-validation; compared with a "guess the average" baseline.
- **Synthetic data:** root-cause drivers are picked per scenario; retry rate, RTT, loss, retransmits and throughput are *derived* from them with physically-sensible formulas plus noise (see `_make_scenario` in `collect_metrics.py`).

## 5. Data dictionary (`wireless_dataset.csv`)

| Column | Meaning | Typical healthy value |
|---|---|---|
| `sample_id` | Row number | - |
| `channel` | Wi-Fi channel (informational, not a model input) | 1/6/11 or 36+ |
| `band_ghz` | 2.4 or 5.0 | 5.0 |
| `rssi_dbm` | Received signal strength | -45 to -65 |
| `noise_floor_dbm` | Background noise | about -95 |
| `snr_db` | rssi - noise | 30+ |
| `channel_utilization_pct` | Busy airtime | under 35 |
| `retry_rate_pct` | % of 802.11 frames re-sent | under 8 |
| `tcp_retransmits` | TCP retransmissions in a ~10 s test | under 10 |
| `rtt_ms` | Round-trip time | under 25 |
| `packet_loss_pct` | End-to-end loss | under 0.5 |
| `throughput_mbps` | **Target 1:** measured speed | 100+ on 5 GHz |
| `link_status` | **Target 2:** Healthy / Weak_Signal / Co_Channel_Interference / TCP_Congestion | Healthy |
