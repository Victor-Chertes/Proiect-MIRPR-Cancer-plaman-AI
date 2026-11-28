"""Figures for the stage-4 chapter of the report (run after the stage-4 scripts).

  stage4_<group>.png   AUC of every run of one improvement: 5 x 5 CV (box over the 25
                       folds) and test AUC, with stage-3 V1 as the reference line

Usage: python stage4_figures.py
"""

import json
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from stage3_figures import FIGURES, GRID, INK, MUTED, SERIES

ML = Path(__file__).parent
RESULTS = ML / "results" / "stage4"
REFERENCE = ML / "results" / "stage3" / "full" / "radiomic" / "metrics.json"
TITLES = {"features": "Îmbunătățirea 1: trăsături și reducerea dimensiunii",
          "models": "Îmbunătățirea 2: clasificatori, ansambluri, SMOTE",
          "augment": "Îmbunătățirea 3: augmentarea segmentării"}

plt.rcParams.update({"font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False,
                     "axes.spines.right": False})


def runs(group: str) -> dict:
    return {p.parent.name: json.loads(p.read_text())
            for p in sorted((RESULTS / group).glob("*/metrics.json"),
                                  key=lambda p: p.stat().st_mtime)}


def plot_runs(group: str) -> None:
    data = runs(group)
    if not data:
        return
    ref = json.loads(REFERENCE.read_text())
    names = list(data)
    fig, axes = plt.subplots(1, 2, figsize=(9, 0.42 * len(names) + 1.4), sharey=True)
    for ax, label in zip(axes, ["egfr", "kras"]):
        folds = [data[n]["repeated_cv"][label].get("aucs", []) for n in names]
        box = ax.boxplot(folds, positions=range(len(names)), orientation="horizontal",
                         widths=0.5, patch_artist=True, showfliers=False,
                         medianprops={"color": SERIES[0], "lw": 1.5},
                         whiskerprops={"color": MUTED}, capprops={"color": MUTED})
        for patch in box["boxes"]:
            patch.set(facecolor="#dbe8f8", edgecolor=SERIES[0])
        for y, n in enumerate(names):
            cv = data[n]["repeated_cv"][label]
            ax.plot(cv["auc_mean"], y, "D", ms=5, mfc="white", mec=SERIES[0], mew=1.5,
                    label="CV 5×5: medie" if y == 0 else None)
            ax.plot(data[n]["test"][label]["auc"], y, "o", ms=6, color=SERIES[1], mec="white",
                    mew=1.5, label="test" if y == 0 else None)
        ax.axvline(ref["repeated_cv"][label]["auc_mean"], color=SERIES[2], lw=1.5,
                   label="V1 etapa 3 (CV)")
        ax.axvline(0.5, color=MUTED, lw=1, ls="--")
        ax.set_yticks(range(len(names)), names)
        ax.invert_yaxis()
        ax.set_xlim(0.1, 1.0)
        ax.set_xlabel("AUC")
        ax.set_title(label.upper(), color=INK, fontsize=10, loc="left")
        ax.grid(axis="x", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=3, frameon=False, fontsize=8)
    fig.suptitle(TITLES[group], fontsize=9, color=MUTED, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(FIGURES / f"stage4_{group}.png", dpi=200)
    plt.close(fig)


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    for group in TITLES:
        plot_runs(group)
    print(f"figures written to {FIGURES}")


if __name__ == "__main__":
    main()
