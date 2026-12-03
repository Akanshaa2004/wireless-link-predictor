# Practical lab guide (beginner)

Do the parts in order. Each ends with a **Check** so you know it worked. Menu names can differ slightly between Packet Tracer versions.

---
## Part A - Cisco Packet Tracer: build a WLAN

Goal: Router + Switch + four APs + wireless clients, DHCP, WPA2, channels 1/6/11 on 2.4 GHz and a 5 GHz AP. Reference files: `packet_tracer/README.md`, `packet_tracer/router_config.txt`.

**A1. Place devices** (bottom-left device palette)
- Network Devices > Routers: one **2911** (named R1). Switches: one **2960** (SW1).
- Wireless Devices: three **AccessPoint-PT** (2.4 GHz) and one 5 GHz AP (**AccessPoint-PT-A**, or the -N/-AC variant your version has).
- End Devices: **Server-PT**, four **Laptop-PT**, one **Smartphone-PT** (these already have Wi-Fi cards).

**A2. Cable (Connections > Copper Straight-Through)**
- R1 `GigabitEthernet0/0` <-> SW1 `GigabitEthernet0/1`
- SW1 `FastEthernet0/1..4` <-> each AP's `Port 0`, SW1 `FastEthernet0/5` <-> Server `FastEthernet0`.

**A3. Router + switch config:** open R1 > **CLI**, paste the R1 block from `router_config.txt` (gives 192.168.10.1/24 and a DHCP pool). Paste the (commented) switch block with the `!` removed in SW1 > CLI.
Server > Desktop > IP Configuration: Static `192.168.10.10`, mask `255.255.255.0`, gateway `192.168.10.1`.

**A4. Configure each AP** (click AP > **Config** tab > **Port 1** (the wireless radio)):

| AP | SSID | Channel | Authentication | PSK | Encryption |
|---|---|---|---|---|---|
| AP1 | LAB-2G-CH1 | 1 | WPA2-PSK | `LabPass2025!` | AES |
| AP2 | LAB-2G-CH6 | 6 | WPA2-PSK | `LabPass2025!` | AES |
| AP3 | LAB-2G-CH11 | 11 | WPA2-PSK | `LabPass2025!` | AES |
| AP4 (5 GHz) | LAB-5G | 36 | WPA2-PSK | `LabPass2025!` | AES |

Place AP1/AP2/AP3 far apart on the canvas (use PT's range circles), and the 5 GHz AP near the server.
Why 1, 6, 11? They are the only 2.4 GHz 20 MHz channels that do not overlap each other.

**A5. Connect clients:** Laptop > **Config** > **Wireless0**: set SSID (e.g. `LAB-2G-CH1`), Authentication **WPA2-PSK**, PSK `LabPass2025!`, IP configuration **DHCP**.
For `LAB-5G`, power the laptop off, swap its wireless module for a 5 GHz one (e.g. `PT-LAPTOP-NM-1W-A` if your version offers it), power on, then configure the same way.
You can also use Laptop > **Desktop > PC Wireless** to see the SSID list and signal strength.

**A6. Experiments**
1. Move a laptop away from its AP; watch signal strength fall in *PC Wireless > Link Information* until it drops off.
2. Set AP2's channel to **3** (overlapping AP1) and note that the plan is now "wrong" by design - this is what the model calls interference (PT does not simulate the speed loss).
3. Run Server > Desktop > Command Prompt > `ping 192.168.10.21` etc.

**Check:** `show ip dhcp binding` on R1 lists wireless clients; each laptop gets 192.168.10.2x and can `ping 192.168.10.10`.

**Optional extension (WLC):** replace APs with **LAP-PT** + **WLC-PT** on the switch, give the WLC `192.168.10.5`, then create a WLAN (SSID, WPA2-PSK, interface) in the WLC's web GUI (Desktop > Web Browser). Good for explaining centralised management; menus vary by PT version.

> **Be honest in interviews:** Packet Tracer teaches design and configuration. It does not model real RF, retries or interference-driven throughput. That is why the project uses iPerf3 + Wireshark + a dataset for real behaviour.

---
## Part B - iPerf3: measure throughput

**Install:** Windows: unzip a build from https://iperf.fr/iperf-download.php and add its folder to PATH. Linux: `sudo apt install iperf3`. macOS: `brew install iperf3`. Verify: `iperf3 --version`.

**Server (machine A, wired if possible):**
```bash
iperf3 -s              # listens on port 5201; allow it in the firewall
```
Find A's IP: `ipconfig` (Windows) or `ip addr` / `ifconfig` (Linux/macOS).

**Client (machine B, on Wi-Fi) - replace 192.168.1.20 with A's IP:**

| Test | Command | Reading the result |
|---|---|---|
| TCP upload, 10 s | `iperf3 -c 192.168.1.20 -t 10 -i 1` | `Bitrate` = throughput; `Retr` (Linux) = TCP retransmits |
| TCP download | `iperf3 -c 192.168.1.20 -t 10 -R` | server sends to you |
| Parallel streams | `iperf3 -c 192.168.1.20 -t 10 -P 4` | uses more of the link |
| UDP at 50 Mbps | `iperf3 -c 192.168.1.20 -u -b 50M -t 10` | look at `Jitter` and `Lost/Total` |
| UDP find the ceiling | `iperf3 -c 192.168.1.20 -u -b 200M -t 10` | loss rises when you exceed capacity |
| JSON output | `iperf3 -c 192.168.1.20 -t 10 -J` | what `collect_metrics.py` parses |

**Practice on one computer first (no Wi-Fi needed):** terminal 1 `iperf3 -s`, terminal 2 `iperf3 -c 127.0.0.1 -t 5`.

**Log it into the dataset format:**
```bash
python src/collect_metrics.py iperf --server 192.168.1.20 --duration 10 --rssi -62 --noise -95 --util 25 --retry 6 --band 5 --label Healthy
```
(Read RSSI from your OS: Windows `netsh wlan show interfaces`; macOS Option-click the Wi-Fi icon; Linux `iw dev wlan0 link`.)
Repeat in different places (near AP, behind two walls, with a heavy download running) and label what you know. Results append to `data/sample/live_measurements.csv`; train on them with `python src/train_model.py --data data/sample/live_measurements.csv` once you have 100+ labelled rows.

**Check:** with no server running, the script prints a warning and a SIMULATION result instead of crashing.

---
## Part C - Wireshark / TShark: see why

1. **Capture while iPerf3 runs.** Wireshark > select the Wi-Fi interface > capture filter `port 5201` > Start. Run an iPerf3 TCP test. Stop after it ends. Save as `capture.pcapng` (do not commit it).
2. **Find transport trouble.** Display filter `tcp.analysis.retransmission`, then `tcp.analysis.duplicate_ack`. Open *Analyze > Expert Information* for a summary. Few = healthy; bursts = loss.
3. **Graph it.** *Statistics > I/O Graphs*: add a graph with filter `tcp.analysis.retransmission` and watch spikes line up with moving away from the AP.
4. **802.11 view (monitor mode only).** Filters: `wlan.fc.type_subtype == 0x08` (beacons), `wlan.fc.retry == 1` (retries). Retry rate = retry frames / data frames (`wlan.fc.type == 2`).
5. **Export cleanly.**
   - GUI: *View > Time Display Format > Seconds Since Beginning of Capture*, then *File > Export Packet Dissections > As CSV*.
   - TShark (cleaner): command in `wireshark/tshark_commands.md`.
6. **Parse:** `python src/collect_metrics.py parse-csv path/to/export.csv --window 1`

All filters with explanations: `wireshark/filters.md`.

**Check:** `python src/collect_metrics.py parse-csv wireshark/sample_tshark_export.csv --window 5` prints six rows where the 10-20 s windows show about 20% retries and weaker RSSI.

---
## Part D - Close the loop

```bash
python src/predict_diagnostic.py --rssi -80 --util 25 --retry 20 --retrans 25 --band 5
```
Compare the diagnosis with what Wireshark/iPerf3 showed. Disagreement is interesting: write it down; it is your "future work" slide.
