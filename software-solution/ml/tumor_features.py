"""CT preprocessing and tumor features, shared by training (prepare_dataset.py, stage4.py)
and the app backend (backend/model.py), so both compute exactly the same inputs.

Only numpy, scipy and SimpleITK: the backend imports this module without torch or idc-index.
"""

import numpy as np
import SimpleITK as sitk
from scipy import ndimage, stats

CROP_MM = 96
GLCM_LEVELS = 16
HU_RANGE = (-1000, 400)
RING_MM = 5


# ---------------------------------------------------------------- preprocessing

def resample_iso(image: sitk.Image, interp, default: float) -> sitk.Image:
    spacing = image.GetSpacing()
    size = [int(round(n * s)) for n, s in zip(image.GetSize(), spacing)]
    return sitk.Resample(
        image, size, sitk.Transform(), interp, image.GetOrigin(), (1.0, 1.0, 1.0),
        image.GetDirection(), default, image.GetPixelID(),
    )


def crop_around_tumor(ct: sitk.Image, mask: sitk.Image):
    arr_ct = sitk.GetArrayFromImage(ct)
    arr_m = sitk.GetArrayFromImage(mask)
    centre = np.round(np.argwhere(arr_m > 0).mean(axis=0)).astype(int)
    half = CROP_MM // 2
    pad = [(half, half)] * 3
    arr_ct = np.pad(arr_ct, pad, constant_values=-1024)
    arr_m = np.pad(arr_m, pad, constant_values=0)
    sl = tuple(slice(c, c + CROP_MM) for c in centre)
    return arr_ct[sl].astype(np.int16), arr_m[sl].astype(np.uint8)


def crop_from_images(ct: sitk.Image, mask: sitk.Image) -> tuple[np.ndarray, np.ndarray]:
    """Full CT + tumor mask (same grid, any spacing) -> 1 mm isotropic crop, as in training."""
    ct_iso = resample_iso(ct, sitk.sitkLinear, -1024)
    mask_iso = resample_iso(mask, sitk.sitkNearestNeighbor, 0)
    arr_ct, arr_m = crop_around_tumor(ct_iso, mask_iso)
    return arr_ct.astype(np.float32), arr_m > 0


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
