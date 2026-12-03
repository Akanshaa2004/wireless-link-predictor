# GitHub upload checklist

## 0. Before you commit

- [ ] `python src/train_model.py` ran successfully, so `docs/*.png` exist (the README displays them).
- [ ] `git status` shows **no** `.venv/`, `__pycache__/`, `*.pcapng`, `models/*.joblib`, `live_measurements.csv`.
- [ ] No real Wi-Fi passwords, public IPs, or neighbours' SSID/MAC lists in any file.
- [ ] README has your GitHub username in the clone URL.

## 1. One-time Git setup (skip if already done)

```bash
git config --global user.name  "Your Name"
git config --global user.email "you@example.com"
```

## 2. Create an empty repo on GitHub

github.com > **New repository** > name `wireless-link-predictor` > **do not** tick "Add a README / .gitignore / license" > Create.

## 3. Commit and push (run in the project folder)

```bash
cd wireless-link-predictor
git init -b main
git add .
git status                      # review the list one last time
git commit -m "Initial commit: wireless link predictor (data, ML, labs, docs)"
git remote add origin https://github.com/<your-username>/wireless-link-predictor.git
git push -u origin main
```

If GitHub asks for a password, use a **Personal Access Token** (Settings > Developer settings > Tokens) or sign in with GitHub CLI (`gh auth login`).

## 4. Later changes

```bash
git add -A
git commit -m "Describe what you changed"
git push
```

## What NOT to commit

| Item | Why |
|---|---|
| `.venv/`, `__pycache__/` | Machine-specific, large |
| `*.pcap`, `*.pcapng`, `*.cap` | Can contain passwords, MACs, private traffic |
| Raw Wi-Fi scans of real neighbours | Privacy (SSIDs/BSSIDs identify people) |
| `models/*.joblib` | Re-creatable binaries (can be tied to a scikit-learn version) |
| `data/sample/live_measurements.csv` | Your personal measurements/experiments (ignored by default) |
| `.env`, keys, real Wi-Fi PSKs | Secrets |
| Packet Tracer `.pkt` with a real passphrase | PSK is stored inside the file |

(All of the above are already in `.gitignore`.)

## Make the repo resume-ready

- Add a **description** and **topics** on GitHub: `wifi`, `wireless`, `iperf3`, `wireshark`, `machine-learning`, `scikit-learn`, `networking`.
- Pin the repo on your profile; add a link on your resume with one line of impact: "Built wireless link diagnosis (RF -> 802.11 -> TCP -> ML) with iPerf3/Wireshark/Packet Tracer labs".
- Add real-measurement results and a screenshot of your Wireshark I/O graph to `docs/` as you collect them.
