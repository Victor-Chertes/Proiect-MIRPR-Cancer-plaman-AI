"""Stage 4, improvement 1: richer tumor features + feature selection / dimensionality reduction.

Starting point: V1 from stage 3 (7 hand-crafted tumor features + age + sex, logistic
regression), the best model of stage 3 (EGFR AUC 0.64 in 5 x 5 CV on the full dataset).

What changes here
  * the 7 features are extended to 28: shape (sphericity, elongation, flatness, surface),
    first-order intensity (percentiles, skewness, kurtosis, entropy), 3D GLCM texture,
    the peritumoral ring (5 mm around the tumor) and the sharpness of the tumor margin
  * with 28 features and ~116 training patients the model can overfit, so three ways
    of reducing the dimension are compared, all tuned by inner cross-validation:
      ext_l1   L1-penalised logistic regression (embedded feature selection)
      ext_mi   the k best features by mutual information, then logistic regression
      ext_pca  PCA on the standardised features, then logistic regression

The protocol is exactly the one of stage 3 (stage3.py) on the full dataset (146 patients):
same fixed test set, hyper-parameters by 5-fold CV on the training part, Youden threshold
on out-of-fold predictions, 5 x 5 repeated CV as the second estimate. The functions
`evaluate` and `summarise` are reused by stage4_models.py and stage4_augment.py.

Besides performance every run records the two other criteria asked for in stage 4:
size / speed (number of features, model size, training and inference time) and
transparency (which features the model keeps and how often across CV folds).

Usage: python stage4.py
"""

import json
import pickle
import time
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import SimpleITK as sitk
from scipy import ndimage, stats
from sklearn.decomposition import PCA
from sklearn.feature_selection import SelectKBest, mutual_info_classif
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import (GridSearchCV, RepeatedStratifiedKFold, StratifiedKFold,
                                     cross_val_predict)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from stage3 import LABELS, SEED, CV_FOLDS, CV_REPEATS, load_dataset, metrics, split, youden

ML = Path(__file__).parent
DATA = ML / "data"
OUT = ML / "results" / "stage4"
FEATURES = OUT / "features.csv"
BASE7 = ["volume_ml", "diameter_mm", "compactness", "hu_mean", "hu_std", "solid_fraction",
         "ground_glass_fraction"]
CLINICAL = ["age", "sex_m"]
GLCM_LEVELS = 16
HU_RANGE = (-1000, 400)
RING_MM = 5


# ---------------------------------------------------------------- features

def _glcm(q: np.ndarray, mask: np.ndarray) -> dict:
    """3D grey-level co-occurrence matrix (13 directions, distance 1), averaged features."""
    n = GLCM_LEVELS
    i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    offsets = [(dz, dy, dx) for dz in (-1, 0, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1)
               if (dz, dy, dx) > (0, 0, 0)]
    out = {k: [] for k in ("contrast", "dissimilarity", "homogeneity", "energy", "entropy",
                           "correlation")}
    for off in offsets:
        src = tuple(slice(max(0, -d), q.shape[a] - max(0, d)) for a, d in enumerate(off))
        dst = tuple(slice(max(0, d), q.shape[a] - max(0, -d)) for a, d in enumerate(off))
        both = mask[src] & mask[dst]
        if not both.any():
            continue
        counts = np.bincount(q[src][both] * n + q[dst][both], minlength=n * n).reshape(n, n)
        p = counts + counts.T
        p = p / p.sum()
        mu = (i * p).sum()
        var = (((i - mu) ** 2) * p).sum()
        out["contrast"].append((((i - j) ** 2) * p).sum())
        out["dissimilarity"].append((np.abs(i - j) * p).sum())
        out["homogeneity"].append((p / (1 + (i - j) ** 2)).sum())
        out["energy"].append((p ** 2).sum())
        out["entropy"].append(-(p[p > 0] * np.log2(p[p > 0])).sum())
        out["correlation"].append((((i - mu) * (j - mu) * p).sum() / var) if var > 0 else 1.0)
    return {f"glcm_{k}": float(np.mean(v)) for k, v in out.items()}


def load_crop(pid: str) -> tuple[np.ndarray, np.ndarray]:
    ct = sitk.GetArrayFromImage(sitk.ReadImage(str(DATA / "crops" / f"{pid}_ct.nii.gz")))
    mask = sitk.GetArrayFromImage(sitk.ReadImage(str(DATA / "crops" / f"{pid}_mask.nii.gz"))) > 0
    return ct.astype(np.float32), mask


def extended_features(pid: str) -> dict:
    return features_from_arrays(*load_crop(pid))


def features_from_arrays(ct: np.ndarray, mask: np.ndarray) -> dict:
    """V1's 7 features plus 21 new ones, all computed on the 1 mm isotropic crop."""
    hu = ct[mask].astype(float)
    volume = mask.sum()
    border = mask & ~ndimage.binary_erosion(mask)
    coords = np.argwhere(mask).astype(float)
    extent = np.ptp(coords, axis=0) + 1

    # V1 (stage 2/3), unchanged
    f = {
        "volume_ml": volume / 1000,
        "diameter_mm": extent.max(),
        "compactness": volume / max(border.sum(), 1),
        "hu_mean": hu.mean(),
        "hu_std": hu.std(),
        "solid_fraction": (hu > -300).mean(),
        "ground_glass_fraction": ((hu > -800) & (hu <= -300)).mean(),
    }

    # shape: surface from exposed voxel faces, principal axes from the voxel coordinates
    padded = np.pad(mask, 1).astype(np.int8)
    area = sum(np.abs(np.diff(padded, axis=a)).sum() for a in range(3))
    eig = np.sort(np.linalg.eigvalsh(np.cov(coords.T)))[::-1] if volume > 3 else np.ones(3)
    eig = np.clip(eig, 1e-6, None)
    f.update({
        "surface_cm2": area / 100,
        "sphericity": np.pi ** (1 / 3) * (6 * volume) ** (2 / 3) / area,
        "elongation": np.sqrt(eig[1] / eig[0]),
        "flatness": np.sqrt(eig[2] / eig[0]),
    })

    # first-order intensity
    hist = np.histogram(np.clip(hu, *HU_RANGE), bins=GLCM_LEVELS, range=HU_RANGE)[0] / len(hu)
    f.update({
        "hu_p10": np.percentile(hu, 10),
        "hu_p50": np.percentile(hu, 50),
        "hu_p90": np.percentile(hu, 90),
        "hu_skewness": stats.skew(hu),
        "hu_kurtosis": stats.kurtosis(hu),
        "hu_entropy": -(hist[hist > 0] * np.log2(hist[hist > 0])).sum(),
    })

    # texture
    q = ((np.clip(ct, *HU_RANGE) - HU_RANGE[0]) / (HU_RANGE[1] - HU_RANGE[0]) * GLCM_LEVELS)
    q = np.clip(q.astype(np.int64), 0, GLCM_LEVELS - 1)
    f.update(_glcm(q, mask))

    # peritumoral ring and margin sharpness
    ring = ndimage.binary_dilation(mask, iterations=RING_MM) & ~mask
    grad = ndimage.gaussian_gradient_magnitude(ct, sigma=1.0)
    f.update({
        "ring_hu_mean": ct[ring].mean(),
        "ring_hu_std": ct[ring].std(),
        "ring_solid_fraction": (ct[ring] > -300).mean(),
        "margin_gradient": grad[border].mean(),
        "margin_gradient_std": grad[border].std(),
    })
    return {k: float(v) for k, v in f.items()}


def feature_table(ids) -> pd.DataFrame:
    """Extended features for every patient, cached (with the extraction time per patient)."""
    if FEATURES.exists():
        cached = pd.read_csv(FEATURES, index_col=0)
        if set(ids) <= set(cached.index):
            return cached.loc[list(ids)]
    OUT.mkdir(parents=True, exist_ok=True)
    rows, times = {}, []
    for pid in ids:
        t = time.perf_counter()
        rows[pid] = extended_features(pid)
        times.append(time.perf_counter() - t)
    table = pd.DataFrame.from_dict(rows, orient="index")
    table.to_csv(FEATURES)
    (OUT / "feature_timing.json").write_text(json.dumps(
        {"patients": len(times), "seconds_per_patient_mean": float(np.mean(times)),
         "seconds_per_patient_max": float(np.max(times)), "features": table.shape[1]}, indent=2))
    return table


def dataset() -> tuple[pd.DataFrame, list[str]]:
    """Full stage-3 dataset (146 patients) with the extended features and the test flag."""
    df = load_dataset()
    df["test"] = split(df)
    feats = feature_table(df.patient_id).reset_index(drop=True)
    return pd.concat([df, feats], axis=1), list(feats.columns)


# ---------------------------------------------------------------- protocol

def _fit(make, grid, X, y, seed, n_jobs):
    inner = StratifiedKFold(CV_FOLDS, shuffle=True, random_state=seed)
    search = GridSearchCV(make(seed), grid, scoring="roc_auc", cv=inner, n_jobs=n_jobs)
    search.fit(X, y)
    oof = cross_val_predict(search.best_estimator_, X, y, cv=inner, method="predict_proba")[:, 1]
    return search.best_estimator_, search.best_params_, youden(y, oof)


def evaluate(group: str, name: str, make, grid: dict, columns: list[str], df: pd.DataFrame,
             explain=None, cv: bool = True, n_jobs: int = -1) -> dict:
    """Stage-3 protocol for one sklearn model on the given feature columns.

    make(seed) returns an unfitted estimator, grid is searched by inner CV.
    explain(estimator, columns) returns the names of the features the model uses
    (for the selection-stability analysis). Results go to results/stage4/<group>/<name>/.
    """
    out = OUT / group / name
    out.mkdir(parents=True, exist_ok=True)
    train, test = df[~df.test], df[df.test]
    result = {"features": columns, "test": {}, "repeated_cv": {}, "hyperparameters": {},
              "cost": {}, "selected": {}}
    preds = test[["patient_id", "mask_source", "age", "sex"] + LABELS].copy()
    for label in LABELS:
        tr, te = train[train[label].notna()], test[test[label].notna()]
        Xtr, ytr = tr[columns].to_numpy(float), tr[label].astype(int).to_numpy()
        Xte = te[columns].to_numpy(float)
        t = time.perf_counter()
        est, best, thr = _fit(make, grid, Xtr, ytr, SEED, n_jobs)
        fit_s = time.perf_counter() - t
        t = time.perf_counter()
        for _ in range(20):
            prob = est.predict_proba(Xte)[:, 1]
        predict_ms = (time.perf_counter() - t) / 20 / len(Xte) * 1000
        result["test"][label] = metrics(te[label], prob, thr)
        result["hyperparameters"][label] = {k: (v if isinstance(v, (int, float, str)) or v is None
                                                else str(v)) for k, v in best.items()}
        result["cost"][label] = {"search_and_fit_s": fit_s, "predict_ms_per_patient": predict_ms,
                                 "model_bytes": len(pickle.dumps(est))}
        if explain:
            result["selected"][label] = {"test_model": explain(est, columns)}
        preds.loc[te.index, f"{label}_prob"] = prob
        pickle.dump(est, open(out / f"model_{label}.pkl", "wb"))

        if not cv:
            continue
        known = df[df[label].notna()]
        Xk, yk = known[columns].to_numpy(float), known[label].astype(int).to_numpy()
        aucs, chosen = [], {}
        outer = RepeatedStratifiedKFold(n_splits=CV_FOLDS, n_repeats=CV_REPEATS, random_state=SEED)
        for i, (a, b) in enumerate(outer.split(Xk, yk)):
            e, _, _ = _fit(make, grid, Xk[a], yk[a], i, n_jobs)
            aucs.append(roc_auc_score(yk[b], e.predict_proba(Xk[b])[:, 1]))
            for c in (explain(e, columns) if explain else []):
                chosen[c] = chosen.get(c, 0) + 1
        result["repeated_cv"][label] = {"auc_mean": float(np.mean(aucs)),
                                        "auc_std": float(np.std(aucs)), "folds": len(aucs),
                                        "aucs": [float(x) for x in aucs]}
        if explain:
            result["selected"][label]["cv_frequency"] = {
                k: v / len(aucs) for k, v in sorted(chosen.items(), key=lambda kv: -kv[1])}

    preds.to_csv(out / "test_predictions.csv", index=False)
    (out / "metrics.json").write_text(json.dumps(result, indent=2, default=float))
    for label in LABELS:
        r, c = result["test"][label], result["repeated_cv"].get(label)
        cv_txt = f"  CV {c['auc_mean']:.3f}±{c['auc_std']:.3f}" if c else ""
        print(f"{group}/{name:12s} {label.upper():4s} test AUC {r['auc']:.3f} "
              f"[{r['auc_ci95'][0]:.2f}-{r['auc_ci95'][1]:.2f}] sens {r['sensitivity']:.2f} "
              f"spec {r['specificity']:.2f}{cv_txt}", flush=True)
    return result


def summarise() -> pd.DataFrame:
    """One table with every stage-4 run, plus the stage-3 V1 reference row."""
    rows = []
    paths = [ML / "results" / "stage3" / "full" / "radiomic" / "metrics.json"]
    paths += sorted(OUT.glob("*/*/metrics.json"))
    for path in paths:
        data = json.loads(path.read_text())
        group = "stage3" if "stage3" in path.parts else path.parts[-3]
        for label, r in data["test"].items():
            cv = (data.get("repeated_cv") or {}).get(label, {})
            cost = (data.get("cost") or {}).get(label, {})
            rows.append({"group": group, "model": path.parts[-2], "label": label,
                         "n_features": len(data.get("features", BASE7 + CLINICAL)),
                         "cv_auc_mean": cv.get("auc_mean"), "cv_auc_std": cv.get("auc_std"),
                         "auc": r["auc"], "auc_ci_low": r["auc_ci95"][0],
                         "auc_ci_high": r["auc_ci95"][1],
                         **{k: r[k] for k in ("accuracy", "balanced_accuracy", "sensitivity",
                                              "specificity", "f1", "brier", "threshold")},
                         **cost})
    table = pd.DataFrame(rows).round(4)
    table.to_csv(OUT / "summary.csv", index=False)
    return table


# ---------------------------------------------------------------- improvement 1

def logistic(seed, penalty="l2"):
    if penalty == "l1":
        return LogisticRegression(l1_ratio=1.0, solver="liblinear", class_weight="balanced",
                                  max_iter=5000, random_state=seed)
    return LogisticRegression(class_weight="balanced", max_iter=5000)


def kept_by_l1(est, columns):
    return [c for c, w in zip(columns, est[-1].coef_[0]) if abs(w) > 1e-8]


def kept_by_kbest(est, columns):
    return [c for c, keep in zip(columns, est.named_steps["select"].get_support()) if keep]


def main() -> None:
    df, feats = dataset()
    extended = feats + CLINICAL
    print(f"{len(df)} patients, {len(feats)} tumor features "
          f"({len(feats) - len(BASE7)} new) + age, sex")
    C = [0.01, 0.1, 0.5, 1.0, 10.0]

    evaluate("features", "base7", lambda s: Pipeline(
        [("scale", StandardScaler()), ("clf", logistic(s))]),
        {"clf__C": C}, BASE7 + CLINICAL, df)
    evaluate("features", "ext_l2", lambda s: Pipeline(
        [("scale", StandardScaler()), ("clf", logistic(s))]),
        {"clf__C": C}, extended, df)
    evaluate("features", "ext_l1", lambda s: Pipeline(
        [("scale", StandardScaler()), ("clf", logistic(s, "l1"))]),
        {"clf__C": [0.05, 0.1, 0.2, 0.5, 1.0]}, extended, df, explain=kept_by_l1)
    evaluate("features", "ext_mi", lambda s: Pipeline(
        [("scale", StandardScaler()),
         ("select", SelectKBest(partial(mutual_info_classif, random_state=s))),
         ("clf", logistic(s))]),
        {"select__k": [3, 5, 8, 12], "clf__C": [0.1, 1.0]}, extended, df, explain=kept_by_kbest)
    evaluate("features", "ext_pca", lambda s: Pipeline(
        [("scale", StandardScaler()), ("pca", PCA(random_state=s)), ("clf", logistic(s))]),
        {"pca__n_components": [3, 5, 8, 12], "clf__C": [0.1, 1.0]}, extended, df)

    # domain-driven selection: add one group of new features at a time to V1
    best_name, best_cv = "base7", None
    for group, cols in GROUPS.items():
        r = evaluate("features", f"v1+{group}", lambda s: Pipeline(
            [("scale", StandardScaler()), ("clf", logistic(s))]),
            {"clf__C": C}, BASE7 + cols + CLINICAL, df)
        cv = r["repeated_cv"]["egfr"]["auc_mean"]
        if best_cv is None or cv > best_cv:
            best_name, best_cv = f"v1+{group}", cv
    base_cv = json.loads((OUT / "features" / "base7" / "metrics.json").read_text())
    if best_cv <= base_cv["repeated_cv"]["egfr"]["auc_mean"]:
        best_name = "base7"
    chosen = json.loads((OUT / "features" / best_name / "metrics.json").read_text())["features"]
    (OUT / "selected_features.json").write_text(json.dumps(
        {"run": best_name, "criterion": "EGFR AUC, 5 x 5 repeated CV", "features": chosen}, indent=2))
    print(f"\nselected feature set: {best_name} ({len(chosen)} inputs)")

    table = summarise()
    print("\n", table[table.label == "egfr"][["group", "model", "n_features", "cv_auc_mean",
                                              "auc", "sensitivity", "specificity"]].to_string())


GROUPS = {
    "shape": ["surface_cm2", "sphericity", "elongation", "flatness"],
    "intensity": ["hu_p10", "hu_p50", "hu_p90", "hu_skewness", "hu_kurtosis", "hu_entropy"],
    "texture": ["glcm_contrast", "glcm_dissimilarity", "glcm_homogeneity", "glcm_energy",
                "glcm_entropy", "glcm_correlation"],
    "peritumoral": ["ring_hu_mean", "ring_hu_std", "ring_solid_fraction"],
    "margin": ["margin_gradient", "margin_gradient_std"],
}


def selected_features() -> list[str]:
    """Feature set chosen by improvement 1 (used by stage4_models.py and stage4_augment.py)."""
    return json.loads((OUT / "selected_features.json").read_text())["features"]


if __name__ == "__main__":
    main()
