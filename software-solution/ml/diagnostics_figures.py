"""Diagnostic figures for the latest best model: Stage 4 v1+margin + Logistic Regression.

Generates three figures in documentation/figures/:
  diag_best_confusion.png  Confusion matrices (EGFR & KRAS) on the fixed test set
  diag_best_examples.png   Correctly vs. wrongly classified EGFR test CT slices (2 TP, 2 TN, 1 FP, 1 FN)
  diag_best_loss.png       Train vs. 5-fold CV log-loss across regularization C (EGFR & KRAS)

Usage: python diagnostics_figures.py
"""

import json
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
import SimpleITK as sitk
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, log_loss
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

matplotlib.use("Agg")
import matplotlib.pyplot as plt

import stage4
from stage3 import SEED
from stage3_figures import CROPS, FIGURES, GRID, INK, MUTED, SERIES

ML = Path(__file__).parent
BEST_DIR = ML / "results" / "stage4" / "models" / "lr"

plt.rcParams.update({
    "font.size": 9,
    "axes.edgecolor": MUTED,
    "axes.labelcolor": INK,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "axes.spines.top": False,
    "axes.spines.right": False,
})


def _load_best(label: str):
    meta = json.loads((BEST_DIR / "metrics.json").read_text())
    m = meta["test"][label]
    cv = meta["repeated_cv"][label]
    df = pd.read_csv(BEST_DIR / "test_predictions.csv").dropna(subset=[label, f"{label}_prob"])
    y = df[label].astype(int).to_numpy()
    prob = df[f"{label}_prob"].to_numpy()
    pred = (prob >= m["threshold"]).astype(int)
    return df, y, prob, pred, m, cv


def plot_confusion() -> None:
    fig, axes = plt.subplots(1, 2, figsize=(7.4, 3.6))
    for ax, label in zip(axes, ["egfr", "kras"]):
        _, y, _, pred, m, cv = _load_best(label)
        cm = confusion_matrix(y, pred, labels=[0, 1])
        ax.imshow(cm, cmap="Blues", vmin=0, vmax=max(cm.max(), 1))
        for i in range(2):
            for j in range(2):
                val = cm[i, j]
                color = "white" if val > cm.max() * 0.55 else INK
                tag = ["TN", "FP", "FN", "TP"][i * 2 + j]
                ax.text(j, i, f"{val}\n({tag})", ha="center", va="center",
                        color=color, fontsize=10.5, fontweight="bold")
        ax.set_xticks([0, 1], ["Prezis 0 (wildtype)", "Prezis 1 (mutant)"], fontsize=8)
        ax.set_yticks([0, 1], ["Real 0", "Real 1"], fontsize=8.5)
        ax.set_title(
            f"{label.upper()} — CV AUC {cv['auc_mean']:.2f} · Test AUC {m['auc']:.2f}\n"
            f"Prag {m['threshold']:.2f} · Sens {m['sensitivity']:.2f} · Spec {m['specificity']:.2f}",
            fontsize=8.5, color=INK, pad=8,
        )
        for spine in ax.spines.values():
            spine.set_visible(True)
            spine.set_color(GRID)
    fig.suptitle("Matrice de confuzie — cel mai bun model (Etapa 4: v1+margin + Regresie Logistică)",
                 fontsize=9.5, color=INK, y=0.98)
    fig.subplots_adjust(top=0.78, bottom=0.12, left=0.10, right=0.96, wspace=0.28)
    fig.savefig(FIGURES / "diag_best_confusion.png", dpi=200)
    plt.close(fig)


def plot_examples() -> None:
    """Two TP, two TN, one FP, one FN for EGFR on the best model."""
    df, _, _, pred, m, _ = _load_best("egfr")
    df = df.copy()
    df["pred"] = pred
    cases = []
    specs = [
        ((1, 1), 2, "Corect: mutant (TP)", "#137333"),
        ((0, 0), 2, "Corect: wildtype (TN)", "#137333"),
        ((0, 1), 1, "Greșit: fals pozitiv (FP)", "#c5221f"),
        ((1, 0), 1, "Greșit: fals negativ (FN)", "#c5221f"),
    ]
    for (truth, pr), n, title, color in specs:
        group = df[(df.egfr == truth) & (df.pred == pr)]
        group = group.sort_values("egfr_prob", ascending=(pr == 0))
        cases += [(row, title, color) for _, row in group.head(n).iterrows()]

    fig, axes = plt.subplots(1, len(cases), figsize=(2.2 * len(cases), 3.1))
    for ax, (row, title, color) in zip(np.atleast_1d(axes), cases):
        ct = sitk.GetArrayFromImage(sitk.ReadImage(str(CROPS / f"{row.patient_id}_ct.nii.gz")))
        mask = sitk.GetArrayFromImage(sitk.ReadImage(str(CROPS / f"{row.patient_id}_mask.nii.gz")))
        z = int(mask.sum(axis=(1, 2)).argmax())
        ax.imshow(np.clip(ct[z], -1350, 150), cmap="gray")
        ax.contour(mask[z], levels=[0.5], colors="#ffcc00", linewidths=1.1)
        ax.set_title(f"{title}\n{row.patient_id} · P(EGFR+) = {row.egfr_prob:.2f}",
                     fontsize=7.5, color=color, fontweight="bold")
        ax.axis("off")
    fig.suptitle(
        f"Exemple clasificate corect vs. greșit — Etapa 4: v1+margin + LR (EGFR, prag {m['threshold']:.2f})",
        fontsize=9, color=INK, y=0.97,
    )
    fig.subplots_adjust(top=0.78, bottom=0.04, left=0.02, right=0.98, wspace=0.10)
    fig.savefig(FIGURES / "diag_best_examples.png", dpi=200)
    plt.close(fig)


def plot_loss() -> None:
    """Train vs. 5-fold CV log-loss across regularization C for v1+margin + LR."""
    df, _ = stage4.dataset()
    cols = stage4.selected_features()
    train = df[~df.test]
    C_vals = [0.005, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0]

    fig, axes = plt.subplots(1, 2, figsize=(9.0, 3.6), sharey=True)
    for ax, label in zip(axes, ["egfr", "kras"]):
        tr = train[train[label].notna()]
        X = tr[cols].to_numpy(float)
        y = tr[label].astype(int).to_numpy()
        cv = StratifiedKFold(5, shuffle=True, random_state=SEED)

        tr_losses, va_losses = [], []
        for c in C_vals:
            fold_tr, fold_va = [], []
            for a, b in cv.split(X, y):
                pipe = Pipeline([
                    ("scale", StandardScaler()),
                    ("clf", LogisticRegression(C=c, class_weight="balanced", max_iter=5000)),
                ])
                pipe.fit(X[a], y[a])
                p_tr = np.clip(pipe.predict_proba(X[a])[:, 1], 1e-6, 1 - 1e-6)
                p_va = np.clip(pipe.predict_proba(X[b])[:, 1], 1e-6, 1 - 1e-6)
                fold_tr.append(log_loss(y[a], p_tr))
                fold_va.append(log_loss(y[b], p_va))
            tr_losses.append(np.mean(fold_tr))
            va_losses.append(np.mean(fold_va))

        _, y_te, p_te, _, m_te, _ = _load_best(label)
        te_loss = log_loss(y_te, np.clip(p_te, 1e-6, 1 - 1e-6))

        ax.plot(C_vals, tr_losses, "o-", color=SERIES[0], lw=2, label="Train log-loss (CV)")
        ax.plot(C_vals, va_losses, "s-", color=SERIES[1], lw=2, label="Validare log-loss (CV)")
        ax.axhline(te_loss, color=SERIES[4], lw=1.5, ls="-.",
                   label=f"Test log-loss = {te_loss:.2f} (AUC {m_te['auc']:.2f})")
        ax.axhline(np.log(2), color=MUTED, lw=1, ls="--", label="Baseline aleator (ln 2 = 0.69)")
        ax.set_xscale("log")
        ax.set_xlabel("Regularizare C (LogisticRegression, 11 intrări)")
        ax.set_title(f"{label.upper()}", fontsize=9.5, color=INK, loc="left")
        ax.grid(color=GRID, lw=0.7)
        ax.legend(fontsize=7.3, frameon=False, loc="lower left")
    axes[0].set_ylabel("Binary Cross-Entropy (Log-Loss)")
    fig.suptitle("Verificare loss — Etapa 4: v1+margin + Regresie Logistică",
                 fontsize=9.5, color=INK, y=0.98)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(FIGURES / "diag_best_loss.png", dpi=200)
    plt.close(fig)


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    plot_confusion()
    plot_examples()
    plot_loss()
    print(f"Best-model diagnostic figures written to {FIGURES}")


if __name__ == "__main__":
    main()
