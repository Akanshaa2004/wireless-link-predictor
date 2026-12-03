# Interview cheat sheet - 8 questions answered from this project

**30-second pitch:** "I built an end-to-end wireless project: I modelled how signal quality, interference and 802.11 retries drive TCP/UDP throughput, designed a WLAN in Packet Tracer, measured links with iPerf3 and Wireshark, and trained Random Forest models that predict throughput and diagnose the root cause, with tuning advice. The demo dataset is synthetic and physics-based; the pipeline is built to ingest real measurements."

### 1. RSSI vs SNR - which matters more?
RSSI is received signal power (dBm). SNR is signal minus noise floor (dB). **SNR decides the modulation rate**, so SNR matters more. A strong RSSI (-55) with a raised noise floor (-80) from interference gives only 25 dB SNR. In my data generator, SNR feeds a sigmoid that sets the PHY rate. In the trained models, the *diagnosis* leans on a mix (RTT, channel utilization, TCP retransmits, RSSI, noise floor), while *throughput* leans on packet loss and band, which are downstream symptoms of low SNR. Importances of correlated features are shared, so I read them as "what the model uses", not as pure causes.

### 2. Why does throughput fall as SNR falls?
Rate adaptation steps down to more robust, slower modulation/coding (fewer bits per symbol), so each frame takes longer airtime. Lower SNR also corrupts frames, causing retries that waste more airtime. Slow clients also reduce capacity for everyone on the channel.

### 3. 802.11 retries vs TCP retransmissions?
Retries are Layer 2: the sender gets no ACK and resends the frame with the Retry bit set (`wlan.fc.retry == 1`), invisible to TCP. TCP retransmissions are Layer 4: a segment was lost or timed out end-to-end. Wi-Fi retries mask loss until the retry limit or queue limit is hit, so a bad radio shows first as high retry rate and RTT, later as TCP retransmits. High TCP retransmits with a *clean* radio points to congestion or the wired side.

### 4. Co-channel vs adjacent-channel interference; why 1, 6, 11?
Co-channel: APs on the *same* channel share airtime politely (CSMA/CA) so throughput divides but frames decode. Adjacent-channel: partially overlapping channels (e.g. 3 vs 6) corrupt each other's frames and cannot defer properly, which is worse. 2.4 GHz channels are 5 MHz apart but 20 MHz wide, so only 1/6/11 do not overlap. 5 GHz has many more clean channels but shorter range.

### 5. TCP vs UDP in iPerf3 testing?
TCP measures realistic, congestion-controlled goodput and shows retransmits/RTT (Linux). UDP at a fixed rate measures raw capacity, **loss and jitter** without TCP hiding or reacting to loss; use it for voice/video suitability and to find the ceiling. Always test both directions (`-R`) and multiple streams (`-P`), and repeat tests; Wi-Fi varies run to run.

### 6. "Wi-Fi is slow" - how do you diagnose it?
1) Wi-Fi scan: RSSI/SNR and channel crowding. 2) iPerf3 to a wired server to separate Wi-Fi from internet issues. 3) Wireshark: retry rate, beacons, then TCP retransmissions/dup ACKs/RTT. 4) Classify: weak signal (low RSSI/SNR, high retries), interference (decent RSSI, high utilization/noise), congestion (clean radio, many retransmits, high RTT). 5) Fix and re-measure. My `predict_diagnostic.py` encodes this triage.

### 7. Why Random Forest, how did you evaluate, and what are the limits?
Random Forest captures non-linear effects (the SNR-to-rate S-curve), needs no scaling, and gives explainable feature importances. I used a stratified 80/20 split plus 5-fold CV, reported MAE/RMSE/R² against a mean-guess baseline and accuracy with a confusion matrix. **Limits:** the data is synthetic, so ~99% accuracy shows the pipeline works, not real-world performance; the model inherits my formulas (there is "leakage by construction"); classes are cleanly separated unlike reality. Next steps: collect labelled real data across rooms/times, test on a different location (domain shift), add UDP jitter and time-series features.

### 8. 2.4 GHz vs 5 GHz trade-offs, and what about channel width?
2.4 GHz: better wall penetration and range, only three clean channels, crowded by neighbours, Bluetooth and microwaves. 5 GHz: more channels, less interference, higher rates, but weaker through walls. Wider channels (40/80 MHz) raise peak rate but lower SNR (more noise bandwidth) and reduce the number of non-overlapping channels; use 20 MHz on 2.4 GHz and 40-80 MHz on 5 GHz only where the spectrum is clean. Also: lower TX power to reduce co-channel overlap, and raise minimum data rates to encourage roaming.

---
**Likely follow-ups to prepare:** What is CSMA/CA? What is airtime fairness? What is MCS? How do roaming (802.11r/k/v) and band steering help? What is bufferbloat and how does SQM fix it? How would you productionise this (streaming metrics from APs/controllers, drift monitoring, retraining)?
