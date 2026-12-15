from datetime import datetime, timezone
import os
from uuid import uuid4

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    r2_score
)
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor
from sqlalchemy.exc import SQLAlchemyError

from extensions import db
from models.prediction import ModelVersion
from ml.features import FEATURE_NAMES, build_training_dataset


TARGET_DEFINITION = (
    "Final percentage and academic risk level are derived from completed "
    "StudentSemesterResult records; At Risk means a final percentage below the "
    "configured cutoff or at least one failed subject. Features are reconstructed "
    "from records available on or before each configured checkpoint."
)


def _estimator_classes(estimator):
    if hasattr(estimator, "classes_"):
        return estimator.classes_
    return estimator[-1].classes_


def grouped_holdout_indices(student_ids, test_size=0.25, random_state=20261215):
    if len(np.unique(student_ids)) < 2:
        raise ValueError("A grouped holdout requires at least two distinct students.")
    splitter = GroupShuffleSplit(
        n_splits=1,
        test_size=test_size,
        random_state=random_state
    )
    train_indices, test_indices = next(splitter.split(
        np.zeros(len(student_ids)),
        groups=student_ids
    ))
    if set(student_ids[train_indices]).intersection(student_ids[test_indices]):
        raise RuntimeError("Student groups overlap across the training and test split.")
    return train_indices, test_indices


def train_and_compare(instance_path):
    from services.policies import get_policies

    policies = get_policies()
    dataset = build_training_dataset(policies)
    distinct_students = np.unique(dataset.student_ids)
    if len(distinct_students) < 8:
        raise ValueError(
            "At least eight distinct students with completed outcomes are required "
            "for a grouped train/test comparison."
        )

    train_indices, test_indices = grouped_holdout_indices(dataset.student_ids)
    x_train = dataset.features[train_indices]
    x_test = dataset.features[test_indices]
    y_regression_train = dataset.final_percentages[train_indices]
    y_regression_test = dataset.final_percentages[test_indices]
    y_risk_train = dataset.risk_labels[train_indices]
    y_risk_test = dataset.risk_labels[test_indices]
    if len(np.unique(y_risk_train)) < 2:
        raise ValueError(
            "The grouped training partition contains fewer than two risk classes. "
            "Add more completed outcomes across risk levels and retry."
        )
    if "At Risk" not in set(y_risk_train):
        raise ValueError(
            "The grouped training partition contains no At Risk outcomes. "
            "Add completed outcomes for at-risk students before training."
        )

    regression_estimators = {
        "Linear Regression": make_pipeline(
            StandardScaler(),
            LinearRegression()
        ),
        "Decision Tree Regressor": DecisionTreeRegressor(
            max_depth=8,
            min_samples_leaf=4,
            random_state=20261215
        ),
        "Random Forest Regressor": RandomForestRegressor(
            n_estimators=200,
            min_samples_leaf=3,
            random_state=20261215,
            n_jobs=-1
        )
    }
    classification_estimators = {
        "Logistic Regression": make_pipeline(
            StandardScaler(),
            LogisticRegression(
                max_iter=2000,
                class_weight="balanced",
                random_state=20261215
            )
        ),
        "Decision Tree Classifier": DecisionTreeClassifier(
            max_depth=8,
            min_samples_leaf=4,
            class_weight="balanced",
            random_state=20261215
        ),
        "Random Forest Classifier": RandomForestClassifier(
            n_estimators=200,
            min_samples_leaf=3,
            class_weight="balanced_subsample",
            random_state=20261215,
            n_jobs=-1
        )
    }

    trained = []
    for name, estimator in regression_estimators.items():
        estimator.fit(x_train, y_regression_train)
        predictions = estimator.predict(x_test)
        metrics = {
            "mae": round(float(mean_absolute_error(y_regression_test, predictions)), 4),
            "rmse": round(float(np.sqrt(mean_squared_error(
                y_regression_test,
                predictions
            ))), 4),
            "r2": round(float(r2_score(y_regression_test, predictions)), 4),
            "train_samples": int(len(train_indices)),
            "test_samples": int(len(test_indices)),
            "train_students": int(len(np.unique(dataset.student_ids[train_indices]))),
            "test_students": int(len(np.unique(dataset.student_ids[test_indices])))
        }
        trained.append({
            "task": "percentage_regression",
            "name": name,
            "estimator": estimator,
            "metrics": metrics,
            "best": False
        })

    for name, estimator in classification_estimators.items():
        estimator.fit(x_train, y_risk_train)
        predictions = estimator.predict(x_test)
        metrics = {
            "accuracy": round(float(accuracy_score(y_risk_test, predictions)), 4),
            "balanced_accuracy": round(float(balanced_accuracy_score(
                y_risk_test,
                predictions
            )), 4),
            "f1_macro": round(float(f1_score(
                y_risk_test,
                predictions,
                average="macro",
                zero_division=0
            )), 4),
            "train_samples": int(len(train_indices)),
            "test_samples": int(len(test_indices)),
            "train_students": int(len(np.unique(dataset.student_ids[train_indices]))),
            "test_students": int(len(np.unique(dataset.student_ids[test_indices]))),
            "risk_classes": [str(label) for label in _estimator_classes(estimator)]
        }
        trained.append({
            "task": "risk_classification",
            "name": name,
            "estimator": estimator,
            "metrics": metrics,
            "best": False
        })

    regression_models = [
        row for row in trained if row["task"] == "percentage_regression"
    ]
    classification_models = [
        row for row in trained if row["task"] == "risk_classification"
    ]
    min(regression_models, key=lambda row: row["metrics"]["mae"])["best"] = True
    max(
        classification_models,
        key=lambda row: (
            row["metrics"]["f1_macro"],
            row["metrics"]["balanced_accuracy"]
        )
    )["best"] = True

    artifact_directory = os.path.join(instance_path, "ml_models")
    os.makedirs(artifact_directory, exist_ok=True)
    saved_artifacts = []
    versions = []
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    try:
        for row in trained:
            version = (
                f"{row['task']}-{timestamp}-{uuid4().hex[:8]}"
            )
            artifact_path = os.path.join(artifact_directory, f"{version}.joblib")
            joblib.dump({
                "estimator": row["estimator"],
                "feature_names": FEATURE_NAMES,
                "training_medians": np.median(x_train, axis=0).tolist(),
                "risk_classes": (
                    [str(label) for label in _estimator_classes(row["estimator"])]
                    if row["task"] == "risk_classification"
                    else []
                ),
                "target_definition": TARGET_DEFINITION
            }, artifact_path)
            saved_artifacts.append(artifact_path)
            versions.append(ModelVersion(
                version=version,
                task=row["task"],
                algorithm=row["name"],
                feature_names=FEATURE_NAMES,
                evaluation_metrics=row["metrics"],
                target_definition=TARGET_DEFINITION,
                artifact_path=os.path.join("ml_models", f"{version}.joblib"),
                dataset_version=(
                    f"historical-results-v1-{len(distinct_students)}-students"
                ),
                is_active=row["best"]
            ))

        for task in {"percentage_regression", "risk_classification"}:
            ModelVersion.query.filter_by(task=task, is_active=True).update(
                {ModelVersion.is_active: False},
                synchronize_session=False
            )
        db.session.add_all(versions)
        db.session.commit()
    except (OSError, SQLAlchemyError):
        db.session.rollback()
        for artifact_path in saved_artifacts:
            if os.path.exists(artifact_path):
                os.remove(artifact_path)
        raise

    return [
        {
            "task": row["task"],
            "algorithm": row["name"],
            "metrics": row["metrics"],
            "active": row["best"]
        }
        for row in trained
    ]
