"""EGFR classifier ("virtual biopsy"): the best model of stage 4, exported by ml/export_model.py.

Pipeline for one patient, identical to training:
  CT volume + tumor mask (NIfTI, same grid) -> 1 mm isotropic resampling -> 96 mm crop around
  the tumor -> 9 tumor features (ml/tumor_features.py) + age + sex -> logistic regression.

Only EGFR is predicted: the KRAS model of stage 4 is below chance (CV AUC 0.36).
"""

import json
import os
import pickle
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import SimpleITK as sitk

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ml"))
from tumor_features import crop_from_images, features_from_arrays  # noqa: E402

MODELS = Path(__file__).parent / "models"
CARD = json.loads((MODELS / "egfr_lr.json").read_text())
PIPELINE = pickle.load(open(MODELS / "egfr_lr.pkl", "rb"))
MODEL_NAME = CARD["name"]

# Inputs grouped for the explanation. Density inputs are strongly correlated and get large
# weights of opposite signs, so only their sum per group is meaningful.
GROUPS = {
    "Densitatea și compoziția tumorii": ["hu_mean", "hu_std", "solid_fraction",
                                         "ground_glass_fraction"],
    "Dimensiunea și forma": ["volume_ml", "diameter_mm", "compactness"],
    "Marginea tumorii": ["margin_gradient", "margin_gradient_std"],
    "Vârsta": ["age"],
    "Sexul": ["sex_m"],
}


class InvalidScan(ValueError):
    """The uploaded files cannot be used by the model (message is shown to the user)."""


def _read(data: bytes, filename: str) -> sitk.Image:
    suffix = ".nii.gz" if filename.lower().endswith(".gz") else ".nii"
    fd, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        image = sitk.ReadImage(path)
    except RuntimeError as e:
        raise InvalidScan(f"Fișierul {filename} nu este un NIfTI valid.") from e
    finally:
        os.remove(path)
    if image.GetDimension() != 3:
        raise InvalidScan(f"{filename} trebuie să fie un volum 3D.")
    return image


def _load(ct_bytes, ct_name, mask_bytes, mask_name):
    ct = sitk.Cast(_read(ct_bytes, ct_name), sitk.sitkFloat32)
    mask = _read(mask_bytes, mask_name)
    if ct.GetSize() != mask.GetSize():
        raise InvalidScan(f"Masca are dimensiunile {mask.GetSize()}, volumul {ct.GetSize()}.")
    mask = sitk.Cast(mask > 0, sitk.sitkUInt8)
    mask.CopyInformation(ct)  # same voxel grid, so take the CT geometry
    if not sitk.GetArrayViewFromImage(mask).any():
        raise InvalidScan("Masca tumorii este goală.")
    if sitk.GetArrayViewFromImage(ct).min() > -500:
        raise InvalidScan("Volumul nu pare să fie un CT în unități Hounsfield.")
    return ct, mask


def predict(ct_bytes: bytes, ct_name: str, mask_bytes: bytes, mask_name: str,
            age: int, sex: str) -> dict:
    """EGFR probability for one patient, with the measurements and the per-group contributions."""
    t = time.perf_counter()
    ct, mask = _load(ct_bytes, ct_name, mask_bytes, mask_name)
    feats = features_from_arrays(*crop_from_images(ct, mask))
    inputs = {**feats, "age": float(age), "sex_m": float(sex == "M")}
    x = np.array([[inputs[c] for c in CARD["features"]]])
    probability = float(PIPELINE.predict_proba(x)[0, 1])

    # logistic regression: log-odds = intercept + sum(coef * standardised input), and the
    # standardised input is 0 for an average training patient
    scale, clf = PIPELINE.named_steps["scale"], PIPELINE.named_steps["clf"]
    contrib = dict(zip(CARD["features"], clf.coef_[0] * scale.transform(x)[0]))
    groups = sorted(((g, float(sum(contrib[c] for c in cols))) for g, cols in GROUPS.items()),
                    key=lambda kv: -abs(kv[1]))
    threshold = CARD["threshold"]
    ev = CARD["evaluation"]
    return {
        "model": MODEL_NAME,
        "seconds": round(time.perf_counter() - t, 2),
        "biomarkers": [{
            "name": "EGFR",
            "description": "Mutație EGFR",
            "probability": probability,
            "threshold": threshold,
            "positive": probability >= threshold,
        }],
        "explanation": [{"group": g, "contribution": c} for g, c in groups],
        "measurements": {k: feats[k] for k in ("volume_ml", "diameter_mm", "hu_mean",
                                               "solid_fraction", "ground_glass_fraction")},
        "performance": {"cv_auc": ev["cv_auc_mean"], "cv_auc_std": ev["cv_auc_std"],
                        "test_auc": ev["test_auc"], "patients": CARD["patients"]},
    }
