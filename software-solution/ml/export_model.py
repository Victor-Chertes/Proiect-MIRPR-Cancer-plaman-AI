"""Stage 5: export the best stage-4 model for the app backend.

The best model of stage 4 is `lr` (stage4_models.py): logistic regression with balanced class
weights on the 11 inputs chosen by improvement 1 (V1's 7 tumor features + margin sharpness +
age + sex). Stage 4 fitted it on the training part only, to keep the test set for evaluation.
For the app it is refitted on every patient with a known EGFR status, with the C chosen in
stage 4. The decision threshold is the Youden threshold on out-of-fold predictions (5-fold CV
on all patients), as in the stage-3 protocol.

Only EGFR is exported: the KRAS model is below chance in repeated CV (AUC 0.36).

Output: backend/models/egfr_lr.pkl (sklearn pipeline) and egfr_lr.json (model card).
Usage: python export_model.py   (after stage4.py and stage4_models.py)
"""

import json
import pickle
from datetime import date

import numpy as np
import sklearn
from sklearn.model_selection import StratifiedKFold, cross_val_predict

import stage4
from stage3 import CV_FOLDS, SEED, youden
from stage4_models import lr

OUT = stage4.ML.parent / "backend" / "models"
LABEL = "egfr"


def main() -> None:
    df, _ = stage4.dataset()
    columns = stage4.selected_features()
    stage4_run = json.loads((stage4.OUT / "models" / "lr" / "metrics.json").read_text())
    C = stage4_run["hyperparameters"][LABEL]["clf__C"]

    known = df[df[LABEL].notna()]
    X, y = known[columns].to_numpy(float), known[LABEL].astype(int).to_numpy()
    model = lr(C=C)
    oof = cross_val_predict(model, X, y, method="predict_proba",
                            cv=StratifiedKFold(CV_FOLDS, shuffle=True, random_state=SEED))[:, 1]
    threshold = youden(y, oof)
    model.fit(X, y)

    OUT.mkdir(parents=True, exist_ok=True)
    pickle.dump(model, open(OUT / f"{LABEL}_lr.pkl", "wb"))
    card = {
        "name": f"{LABEL}-lr-v1margin",
        "label": LABEL,
        "trained": date.today().isoformat(),
        "sklearn": sklearn.__version__,
        "features": columns,
        "C": C,
        "threshold": threshold,
        "patients": int(len(y)),
        "positives": int(y.sum()),
        "evaluation": {
            "cv_auc_mean": stage4_run["repeated_cv"][LABEL]["auc_mean"],
            "cv_auc_std": stage4_run["repeated_cv"][LABEL]["auc_std"],
            "test_auc": stage4_run["test"][LABEL]["auc"],
            "test_auc_ci95": stage4_run["test"][LABEL]["auc_ci95"],
            "source": "results/stage4/models/lr/metrics.json (fit on the training part only)",
        },
        # mean of each input over the training patients: the reference for explanations
        "feature_means": dict(zip(columns, np.mean(X, axis=0).tolist())),
    }
    (OUT / f"{LABEL}_lr.json").write_text(json.dumps(card, indent=2))
    print(f"{LABEL}: {len(y)} patients ({y.sum()} positive), C={C}, threshold {threshold:.3f}, "
          f"out-of-fold AUC on all patients {sklearn.metrics.roc_auc_score(y, oof):.3f}")
    print(f"saved {OUT / f'{LABEL}_lr.pkl'}")


if __name__ == "__main__":
    main()
