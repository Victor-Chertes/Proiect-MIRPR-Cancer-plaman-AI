"""Stage 4, improvement 2: other classifiers, ensembling and class balancing (SMOTE).

Input: the feature set chosen by improvement 1 (stage4.py: V1's 7 tumor features +
margin sharpness + age + sex, 11 inputs). The classifier is the only thing that changes;
the protocol is the stage-3 one, through stage4.evaluate.

Models compared
  lr          logistic regression with balanced class weights (reference, = stage4 v1+margin)
  lr_smote    logistic regression trained on SMOTE-oversampled data instead of class weights
              (SMOTE is applied inside every CV fold, never on validation or test patients)
  bagging_lr  bagging of 50 logistic regressions on 80 % bootstrap samples
  rf          random forest (bagging of decision trees + random feature subsets)
  gb          gradient boosting with shallow trees (boosting)
  voting      soft voting of lr + rf + gb (average of the probabilities)
  stacking    lr + rf + gb as base models, a logistic regression on their out-of-fold
              probabilities as meta-model

Usage: python stage4_models.py   (after stage4.py)
"""

from imblearn.over_sampling import SMOTE
from imblearn.pipeline import Pipeline as ImbPipeline
from sklearn.ensemble import (BaggingClassifier, GradientBoostingClassifier,
                              RandomForestClassifier, StackingClassifier, VotingClassifier)
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

import stage4


def lr(seed=0, C=0.5):
    return Pipeline([("scale", StandardScaler()),
                     ("clf", LogisticRegression(C=C, class_weight="balanced", max_iter=5000))])


def rf(seed, depth=3, leaf=5):
    return RandomForestClassifier(n_estimators=300, max_depth=depth, min_samples_leaf=leaf,
                                  max_features="sqrt", class_weight="balanced_subsample",
                                  random_state=seed)


def gb(seed, depth=1, rate=0.05, n=100):
    return GradientBoostingClassifier(n_estimators=n, max_depth=depth, learning_rate=rate,
                                      subsample=0.8, random_state=seed)


MODELS = {
    "lr": (lambda s: lr(s), {"clf__C": [0.01, 0.1, 0.5, 1.0, 10.0]}),
    "lr_smote": (lambda s: ImbPipeline([
        ("scale", StandardScaler()), ("smote", SMOTE(random_state=s)),
        ("clf", LogisticRegression(max_iter=5000))]),
        {"smote__k_neighbors": [3, 5], "clf__C": [0.01, 0.1, 0.5, 1.0, 10.0]}),
    "bagging_lr": (lambda s: BaggingClassifier(lr(s), n_estimators=50, max_samples=0.8,
                                               random_state=s),
                   {"estimator__clf__C": [0.1, 0.5, 1.0]}),
    "rf": (lambda s: rf(s), {"max_depth": [2, 3, 5], "min_samples_leaf": [3, 5, 10]}),
    "gb": (lambda s: gb(s), {"max_depth": [1, 2], "learning_rate": [0.03, 0.1],
                             "n_estimators": [50, 150]}),
    "voting": (lambda s: VotingClassifier([("lr", lr(s)), ("rf", rf(s)), ("gb", gb(s))],
                                          voting="soft"),
               {"lr__clf__C": [0.1, 1.0]}),
    # base models fixed at their usual best settings (no grid) and a 3-fold inner CV:
    # stacking already cross-validates internally, a grid on top is ~10x slower
    "stacking": (lambda s: StackingClassifier(
        [("lr", lr(s)), ("rf", RandomForestClassifier(
            n_estimators=100, max_depth=3, min_samples_leaf=5,
            class_weight="balanced_subsample", random_state=s)), ("gb", gb(s))],
        final_estimator=LogisticRegression(C=1.0, max_iter=5000), cv=3),
        {"final_estimator__C": [1.0]}),
}


def main() -> None:
    import sys
    df, _ = stage4.dataset()
    columns = stage4.selected_features()
    print(f"{len(df)} patients, inputs: {', '.join(columns)}")
    only = sys.argv[1:] or list(MODELS)
    for name, (make, grid) in [(n, MODELS[n]) for n in only]:
        stage4.evaluate("models", name, make, grid, columns, df)
    table = stage4.summarise()
    print("\n", table[(table.label == "egfr") & table.group.isin(["stage3", "models"])][
        ["model", "cv_auc_mean", "cv_auc_std", "auc", "sensitivity", "specificity", "brier",
         "search_and_fit_s", "predict_ms_per_patient", "model_bytes"]].to_string())


if __name__ == "__main__":
    main()
