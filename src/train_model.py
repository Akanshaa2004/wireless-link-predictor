#!/usr/bin/env python3
"""
train_model.py - Train the two ML models and save results.

  * RandomForestRegressor   -> predicts throughput_mbps          ("how fast?")
  * RandomForestClassifier  -> predicts link_status (root cause)  ("why slow?")

Outputs
  models/throughput_regressor.joblib
  models/link_status_classifier.joblib
  models/model_metadata.json
  docs/metrics.json
  docs/feature_importance.png, predicted_vs_actual.png,
  docs/confusion_matrix.png, dataset_overview.png

Run from the project root (any OS):

    python src/train_model.py
    python src/train_model.py --data data/sample/wireless_dataset.csv --seed 1

If the dataset file does not exist yet it is generated automatically.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# Make `import collect_metrics` work no matter where you launch from.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import joblib
import matplotlib

matplotlib.use("Agg")  # draw to files only; no window needed (works on servers)
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    mean_absolute_error,
    mean_squared_error,
    r2_score,
)
from sklearn.model_selection import cross_val_score, train_test_split

from collect_metrics import (
    DEFAULT_DATASET,
    FEATURE_COLUMNS,
    ROOT,
    SCENARIOS,
    generate_dataset,
)

MODELS_DIR = ROOT / "models"
DOCS_DIR = ROOT / "docs"

# One colour + one marker per class (shape is a second cue, so colour is never alone).
CLASS_STYLE = {
    "Healthy": ("#257de0", "o"),
    "Weak_Signal": ("#f47230", "s"),
    "Co_Channel_Interference": ("#6a4ce2", "^"),
    "TCP_Congestion": ("#008a17", "D"),
}
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"


def style_axes(ax) -> None:
    """Quiet, minimal chart furniture."""
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.xaxis.label.set_color(INK)
    ax.yaxis.label.set_color(INK)
    ax.title.set_color(INK)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)


def load_dataset(path: Path) -> pd.DataFrame:
    if not path.exists():
        print(f"[INFO] {path} not found - generating the synthetic dataset first.")
        path.parent.mkdir(parents=True, exist_ok=True)
        generate_dataset(2000, 42).to_csv(path, index=False)
    df = pd.read_csv(path)
    needed = FEATURE_COLUMNS + ["throughput_mbps", "link_status"]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise SystemExit(f"[ERROR] Dataset is missing columns: {missing}")
    before = len(df)
    df = df.dropna(subset=needed)
    df = df[df["link_status"].isin(SCENARIOS)]
    if len(df) < before:
        print(f"[INFO] Dropped {before - len(df)} incomplete/unknown-label rows.")
    if len(df) < 100:
        raise SystemExit("[ERROR] Need at least 100 usable rows to train.")
    return df.reset_index(drop=True)


def plot_importance(reg, clf, out: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), facecolor="white")
    for ax, model, title in (
        (axes[0], reg, "What drives THROUGHPUT"),
        (axes[1], clf, "What drives the DIAGNOSIS"),
    ):
        imp = pd.Series(model.feature_importances_, index=FEATURE_COLUMNS).sort_values()
        ax.barh(imp.index, imp.values, color="#257de0", height=0.55)
        ax.set_title(title, fontsize=11, loc="left")
        ax.set_xlabel("Importance (share of total)")
        style_axes(ax)
        ax.grid(axis="y", visible=False)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_pred_vs_actual(y_true, y_pred, mae: float, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(5.8, 5.4), facecolor="white")
    ax.scatter(y_true, y_pred, s=14, color="#257de0", alpha=0.55, linewidths=0)
    top = float(max(np.max(y_true), np.max(y_pred))) * 1.05
    ax.plot([0, top], [0, top], color=MUTED, linewidth=1.2, linestyle="--")
    ax.text(top * 0.03, top * 0.92, f"MAE = {mae:.1f} Mbps\nDashed line = perfect",
            fontsize=9, color=MUTED, va="top")
    ax.set_xlim(0, top)
    ax.set_ylim(0, top)
    ax.set_xlabel("Actual throughput (Mbps)")
    ax.set_ylabel("Predicted throughput (Mbps)")
    ax.set_title("Throughput: predicted vs actual (test set)", fontsize=11, loc="left")
    style_axes(ax)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_confusion(cm: np.ndarray, labels: list[str], out: Path) -> None:
    fig, ax = plt.subplots(figsize=(6.4, 5.6), facecolor="white")
    ax.imshow(cm, cmap="Blues")
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    short = [l.replace("_", "\n") for l in labels]
    ax.set_xticklabels(short, fontsize=8)
    ax.set_yticklabels(short, fontsize=8)
    for i in range(len(labels)):
        for j in range(len(labels)):
            colour = "white" if cm[i, j] > cm.max() * 0.55 else INK
            ax.text(j, i, int(cm[i, j]), ha="center", va="center", color=colour, fontsize=11)
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Actual")
    ax.set_title("Diagnosis confusion matrix (test set)", fontsize=11, loc="left")
    ax.tick_params(colors=MUTED)
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_overview(df: pd.DataFrame, out: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.8), facecolor="white")
    for ax, col, xlabel in (
        (axes[0], "rssi_dbm", "RSSI (dBm)  - closer to 0 = stronger"),
        (axes[1], "retry_rate_pct", "802.11 retry rate (%)"),
    ):
        for status in SCENARIOS:
            sub = df[df["link_status"] == status]
            colour, marker = CLASS_STYLE[status]
            ax.scatter(sub[col], sub["throughput_mbps"], s=12, color=colour, marker=marker,
                       alpha=0.5, linewidths=0, label=status.replace("_", " "))
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Throughput (Mbps)")
        style_axes(ax)
    axes[0].set_title("Signal strength vs throughput", fontsize=11, loc="left")
    axes[1].set_title("Retries vs throughput", fontsize=11, loc="left")
    axes[0].legend(frameon=False, fontsize=8, markerscale=1.6, loc="upper left")
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Train throughput + link-status models.")
    ap.add_argument("--data", default=str(DEFAULT_DATASET), help="dataset CSV")
    ap.add_argument("--test-size", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--trees", type=int, default=300, help="trees per forest")
    args = ap.parse_args(argv)

    MODELS_DIR.mkdir(exist_ok=True)
    DOCS_DIR.mkdir(exist_ok=True)

    df = load_dataset(Path(args.data))
    print(f"[OK] Loaded {len(df)} rows from {args.data}")

    X = df[FEATURE_COLUMNS]
    y_tput = df["throughput_mbps"]
    y_stat = df["link_status"]

    # One split used for BOTH models; stratified so every class appears in the test set.
    X_tr, X_te, yt_tr, yt_te, ys_tr, ys_te = train_test_split(
        X, y_tput, y_stat, test_size=args.test_size, random_state=args.seed, stratify=y_stat
    )
    print(f"     train={len(X_tr)} rows, test={len(X_te)} rows (never seen during training)")

    reg = RandomForestRegressor(
        n_estimators=args.trees, min_samples_leaf=2, random_state=args.seed, n_jobs=-1
    )
    clf = RandomForestClassifier(
        n_estimators=args.trees, min_samples_leaf=2, class_weight="balanced",
        random_state=args.seed, n_jobs=-1,
    )
    reg.fit(X_tr, yt_tr)
    clf.fit(X_tr, ys_tr)

    # ---------------- Evaluation on the held-out test set ----------------
    pred_t = reg.predict(X_te)
    mae = mean_absolute_error(yt_te, pred_t)
    rmse = float(np.sqrt(mean_squared_error(yt_te, pred_t)))
    r2 = r2_score(yt_te, pred_t)
    naive_mae = mean_absolute_error(yt_te, np.full(len(yt_te), yt_tr.mean()))

    pred_s = clf.predict(X_te)
    acc = accuracy_score(ys_te, pred_s)
    labels = [s for s in SCENARIOS if s in set(y_stat)]
    cm = confusion_matrix(ys_te, pred_s, labels=labels)

    cv_acc = cross_val_score(clf, X, y_stat, cv=5, scoring="accuracy", n_jobs=-1)
    cv_mae = -cross_val_score(reg, X, y_tput, cv=5, scoring="neg_mean_absolute_error", n_jobs=-1)

    print("\n=== THROUGHPUT REGRESSOR (Mbps) ===")
    print(f"  MAE  : {mae:6.2f}   (average miss, in Mbps)")
    print(f"  RMSE : {rmse:6.2f}   (punishes big misses more)")
    print(f"  R^2  : {r2:6.3f}   (1.0 = perfect, 0 = no better than the average)")
    print(f"  Baseline MAE if we always guessed the mean: {naive_mae:.2f}")
    print(f"  5-fold CV MAE: {cv_mae.mean():.2f} +/- {cv_mae.std():.2f}")

    print("\n=== LINK-STATUS CLASSIFIER ===")
    print(f"  Accuracy: {acc:6.3f}   (5-fold CV: {cv_acc.mean():.3f} +/- {cv_acc.std():.3f})")
    print("\n" + classification_report(ys_te, pred_s, labels=labels, digits=3, zero_division=0))

    print("Feature importances (higher = model relies on it more):")
    imp_reg = pd.Series(reg.feature_importances_, index=FEATURE_COLUMNS).sort_values(ascending=False)
    imp_clf = pd.Series(clf.feature_importances_, index=FEATURE_COLUMNS).sort_values(ascending=False)
    print(pd.DataFrame({"throughput": imp_reg.round(3), "diagnosis": imp_clf.round(3)})
          .sort_values("throughput", ascending=False).to_string())

    # ---------------- Plots ----------------
    plot_importance(reg, clf, DOCS_DIR / "feature_importance.png")
    plot_pred_vs_actual(yt_te.values, pred_t, mae, DOCS_DIR / "predicted_vs_actual.png")
    plot_confusion(cm, labels, DOCS_DIR / "confusion_matrix.png")
    plot_overview(df, DOCS_DIR / "dataset_overview.png")

    # ---------------- Save models + metadata ----------------
    joblib.dump(reg, MODELS_DIR / "throughput_regressor.joblib")
    joblib.dump(clf, MODELS_DIR / "link_status_classifier.joblib")
    metrics = {
        "trained_at": datetime.now().isoformat(timespec="seconds"),
        "rows": int(len(df)),
        "features": FEATURE_COLUMNS,
        "classes": list(clf.classes_),
        "throughput": {"mae": round(mae, 3), "rmse": round(rmse, 3), "r2": round(r2, 4),
                       "baseline_mae": round(naive_mae, 3),
                       "cv_mae_mean": round(float(cv_mae.mean()), 3)},
        "diagnosis": {"accuracy": round(acc, 4), "cv_accuracy_mean": round(float(cv_acc.mean()), 4)},
        "data_note": "Metrics on SYNTHETIC data demonstrate the pipeline, not real-world accuracy.",
    }
    (MODELS_DIR / "model_metadata.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    (DOCS_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print(f"\n[OK] Models saved in {MODELS_DIR}")
    print(f"[OK] Plots + metrics saved in {DOCS_DIR}")
    print("\nREMINDER: this data is synthetic, so high scores show the pipeline works -")
    print("not that it will be this accurate on a real network. Collect real data to find out.")
    print("Next step: python src/predict_diagnostic.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
