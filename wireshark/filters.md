# Wireshark filters cheat sheet

**Display filters** hide packets *after* capture (type in the green bar). **Capture filters** drop packets *during* capture (BPF syntax).

## Transport problems (work on any capture, no monitor mode needed)

| Goal | Display filter |
|---|---|
| All TCP retransmissions | `tcp.analysis.retransmission` |
| Fast retransmissions | `tcp.analysis.fast_retransmission` |
| Duplicate ACKs (receiver saw a gap) | `tcp.analysis.duplicate_ack` |
| Lost segments (a gap was seen) | `tcp.analysis.lost_segment` |
| Receiver overwhelmed | `tcp.analysis.zero_window` |
| Every TCP "problem" flag at once | `tcp.analysis.flags && !tcp.analysis.window_update` |
| Only the iPerf3 conversation | `tcp.port == 5201 \|\| udp.port == 5201` |
| Round-trip time of ACKs | `tcp.analysis.ack_rtt` (add as a column; graph via Statistics > I/O Graphs) |

Reading it: a few retransmissions are normal. Bursts of **dup ACKs followed by a retransmission** = packet loss. Many retransmissions plus high ACK RTT with a *good* radio = congestion/queueing.

## 802.11 problems (need a **monitor-mode** capture)

| Goal | Display filter |
|---|---|
| 802.11 retry frames | `wlan.fc.retry == 1` (newer Wireshark also accepts `wlan.flags.retry == 1`) |
| Retries on data frames only | `wlan.fc.type == 2 && wlan.fc.retry == 1` |
| Data frames (denominator for retry rate) | `wlan.fc.type == 2` |
| Beacons (AP advertising itself, about every 102 ms) | `wlan.fc.type_subtype == 0x08` |
| Beacons from your AP only | `wlan.fc.type_subtype == 0x08 && wlan.ssid == "LAB-5G"` |
| Management frames | `wlan.fc.type == 0` |
| Weak frames | `wlan_radio.signal_dbm < -75` (older: `radiotap.dbm_antsignal < -75`) |
| One device | `wlan.addr == aa:bb:cc:dd:ee:ff` |

**Retry rate** = `retry frames / data frames x 100`. Wireshark shows both counts in the status bar when a filter is applied ("Displayed: ...").
Rules of thumb: under 10% fine, 10-20% watch it, over 20% investigate signal/interference.
Beacon idea: each AP sends ~10 beacons/s; many beacons from many SSIDs on your channel = crowded air, and beacons are sent at the *lowest* rate so lots of SSIDs eat airtime.

## Capture filters (BPF, set before starting)

| Goal | Capture filter |
|---|---|
| Only iPerf3 traffic | `port 5201` |
| Only TCP | `tcp` |
| Only one host | `host 192.168.10.10` |
| Beacons only (monitor mode) | `wlan type mgt subtype beacon` |
| 802.11 retry bit set (monitor mode) | `wlan[1] & 0x08 != 0` |

## Useful clicks

- **Statistics > Conversations**: who sent the most bytes.
- **Statistics > I/O Graphs**: plot `tcp.analysis.retransmission` over time next to all packets.
- **Analyze > Expert Information**: Wireshark's own list of warnings (retransmissions, dup ACKs...).
- **File > Export Packet Dissections > As CSV**: the quick export for `collect_metrics.py` (set *View > Time Display Format > Seconds Since Beginning of Capture* first). For cleaner exports use TShark: see `tshark_commands.md`.
