# TShark (command-line Wireshark) recipes

TShark ships with Wireshark (check `tshark --version`). On Linux: `sudo apt install tshark`.

## 1. Find your interface

```bash
tshark -D
```

## 2. Capture for 30 seconds into a file

```bash
# Normal (non-monitor) capture, e.g. while iperf3 runs. Replace 1 with your interface number/name.
tshark -i 1 -a duration:30 -f "port 5201" -w capture.pcapng
```

Monitor mode (to see 802.11 retries, RSSI, beacons) depends on OS and Wi-Fi card:

- **Linux:** `sudo ip link set wlan0 down && sudo iw dev wlan0 set type monitor && sudo ip link set wlan0 up`
  then `sudo iw dev wlan0 set channel 36` and `sudo tshark -i wlan0 -a duration:30 -w capture.pcapng`.
- **macOS:** `sudo tshark -I -i en0 -a duration:30 -w capture.pcapng` (`-I` = monitor mode; disconnects Wi-Fi meanwhile).
- **Windows:** monitor mode works only with certain adapters (Npcap "Wireless" support); otherwise capture normally and use the TCP filters only.

## 3. Export a clean CSV for `collect_metrics.py`

```bash
tshark -r capture.pcapng -T fields -E header=y -E separator=, -E occurrence=f \
  -e frame.number -e frame.time_relative -e frame.len \
  -e wlan.fc.retry -e radiotap.dbm_antsignal \
  -e tcp.analysis.retransmission -e tcp.analysis.duplicate_ack -e tcp.analysis.ack_rtt \
  > wireshark/my_export.csv
```

(Windows PowerShell: put it on one line and use `| Out-File -Encoding utf8 wireshark\my_export.csv`.)
Newer versions may name fields `wlan.flags.retry` / `wlan_radio.signal_dbm`; the parser accepts both. Normal captures simply leave the Wi-Fi columns empty.

## 4. Turn it into per-second metrics

```bash
python src/collect_metrics.py parse-csv wireshark/my_export.csv --window 1
```

Try it right now on the bundled sample: `python src/collect_metrics.py parse-csv wireshark/sample_tshark_export.csv --window 5`
(it contains a deliberate bad patch between 10 and 20 s: more retries, weaker RSSI, more retransmits).

## 5. Quick one-liners

```bash
tshark -r capture.pcapng -Y "tcp.analysis.retransmission" | wc -l      # count retransmissions (Linux/macOS)
tshark -r capture.pcapng -q -z io,stat,1,"tcp.analysis.retransmission" # retransmissions per second
tshark -r capture.pcapng -q -z expert                                  # Wireshark's expert summary
```

**Privacy:** captures can contain passwords, MAC addresses and neighbours' SSIDs. They are git-ignored; never publish them.
