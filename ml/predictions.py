import os
from datetime import date, timedelta

import joblib
import numpy as np

from extensions import db
from ml.features import FEATURE_NAMES, extract_feature_snapshot
from models.academic_period import AcademicPeriod, StudentSemesterResult
from models.course import Course
from models.enrollment import Enrollment
from models.prediction import ModelVersion, PredictionHistory
from models.student import Student
from services.policies import (
    classify_academic_risk,
    classify_performance,
    get_policies
)


def _load_estimator(model_version, instance_path):
    root = os.path.abspath(instance_path)
    artifact_path = os.path.abspath(os.path.join(root, model_version.artifact_path))
    if os.path.commonpath([root, artifact_path]) != root:
        raise ValueError("The model artifact path is outside the private model directory.")
    artifact = joblib.load(artifact_path)
    if artifact["feature_names"] != FEATURE_NAMES:
        raise ValueError(
            f"Model {model_version.version} was trained with incompatible features."
        )
    return artifact


def _risk_probability(estimator, features):
    classes = (
        estimator.classes_
        if hasattr(estimator, "classes_")
        else estimator[-1].classes_
    )
    probabilities = estimator.predict_proba(features)[0]
    return float(sum(
        probability
        for label, probability in zip(classes, probabilities)
        if str(label) == "At Risk"
    ))


def _explain_risk(estimator, features, training_medians):
    baseline_risk = _risk_probability(estimator, features)
    factors = []
    for index, name in enumerate(FEATURE_NAMES):
        counterfactual = features.copy()
        counterfactual[0, index] = training_medians[index]
        adjusted_risk = _risk_probability(estimator, counterfactual)
        impact = baseline_risk - adjusted_risk
        if abs(impact) < 0.005:
            continue
        factors.append({
            "feature": name,
            "observed_value": round(float(features[0, index]), 3),
            "risk_change_percentage_points": round(impact * 100, 2),
            "direction": "increases" if impact > 0 else "reduces"
        })
    factors.sort(
        key=lambda item: abs(item["risk_change_percentage_points"]),
        reverse=True
    )
    return {
        "method": "single-feature median counterfactual",
        "interpretation": (
            "These are model associations, not causal explanations. Each factor "
            "shows how the model output changes when one observed feature is "
            "replaced with its training-set median."
        ),
        "top_factors": factors[:5]
    }


def _stage(checkpoint_percent):
    if checkpoint_percent <= 33:
        return "early"
    if checkpoint_percent <= 66:
        return "mid"
    return "late"


def _prediction_payload(snapshot, regression_artifact, classification_artifact, policies):
    features = np.asarray(
        [[snapshot[name] for name in FEATURE_NAMES]],
        dtype=float
    )
    percentage = float(
        regression_artifact["estimator"].predict(features)[0]
    )
    percentage = max(0.0, min(100.0, percentage))

    classifier = classification_artifact["estimator"]
    classes = (
        classifier.classes_
        if hasattr(classifier, "classes_")
        else classifier[-1].classes_
    )
    probabilities = classifier.predict_proba(features)[0]
    class_probabilities = {
        str(label): float(probability)
        for label, probability in zip(classes, probabilities)
    }
    risk_level = str(classifier.predict(features)[0])
    risk_probability = class_probabilities.get("At Risk", 0.0)
    return {
        "predicted_final_percentage": round(percentage, 2),
        "predicted_performance_category": classify_performance(
            percentage,
            policies["performance_thresholds"]
        ),
        "predicted_risk_level": risk_level,
        "risk_probability": round(risk_probability * 100, 2),
        "pass_probability": round((1.0 - risk_probability) * 100, 2),
        "confidence": round(max(class_probabilities.values()) * 100, 2),
        "explanation": _explain_risk(
            classifier,
            features,
            classification_artifact["training_medians"]
        )
    }


def run_predictions(instance_path):
    policies = get_policies()
    regression_version = ModelVersion.query.filter_by(
        task="percentage_regression",
        is_active=True
    ).first()
    classification_version = ModelVersion.query.filter_by(
        task="risk_classification",
        is_active=True
    ).first()
    if not regression_version or not classification_version:
        raise ValueError(
            "Train and activate the percentage and risk models before running predictions."
        )

    regression_artifact = _load_estimator(regression_version, instance_path)
    classification_artifact = _load_estimator(
        classification_version,
        instance_path
    )
    periods = AcademicPeriod.query.filter_by(is_active=True).all()
    created_count = 0
    updated_actual_count = 0
    today = date.today()

    for period in periods:
        students = db.session.query(Student).join(
            Enrollment,
            Enrollment.student_id == Student.id
        ).join(
            Course,
            Course.id == Enrollment.course_id
        ).filter(
            Enrollment.academic_year == period.academic_year,
            Student.semester == period.semester,
            Course.semester == period.semester
        ).distinct().order_by(Student.id).all()
        for student in students:
            for checkpoint in policies["prediction_checkpoints"]:
                checkpoint_date = period.start_date + timedelta(days=round(
                    (period.end_date - period.start_date).days * checkpoint / 100
                ))
                if checkpoint_date > today:
                    continue
                snapshot = extract_feature_snapshot(
                    student,
                    period,
                    checkpoint,
                    policies
                )
                if not (
                    snapshot["assessments_completed"]
                    or snapshot["attendance_sessions"]
                ):
                    continue
                payload = _prediction_payload(
                    snapshot,
                    regression_artifact,
                    classification_artifact,
                    policies
                )
                stored_snapshot = {
                    **snapshot,
                    "regression_model_version": regression_version.version,
                    "risk_model_version": classification_version.version
                }
                payload["explanation"]["model_versions"] = {
                    "percentage_regression": regression_version.version,
                    "risk_classification": classification_version.version
                }
                existing = PredictionHistory.query.filter_by(
                    student_id=student.id,
                    period_id=period.id,
                    checkpoint_percent=checkpoint,
                    model_version_id=classification_version.id
                ).order_by(PredictionHistory.predicted_at.desc()).first()
                if existing and existing.feature_snapshot == stored_snapshot:
                    continue
                prediction = PredictionHistory(
                    student_id=student.id,
                    period_id=period.id,
                    model_version_id=classification_version.id,
                    stage=_stage(checkpoint),
                    checkpoint_percent=checkpoint,
                    feature_snapshot=stored_snapshot,
                    **payload
                )
                db.session.add(prediction)
                created_count += 1

    actual_results = StudentSemesterResult.query.join(
        AcademicPeriod,
        StudentSemesterResult.period_id == AcademicPeriod.id
    ).filter(
        AcademicPeriod.end_date < today
    ).all()
    for result in actual_results:
        pending_predictions = PredictionHistory.query.filter_by(
            student_id=result.student_id,
            period_id=result.period_id,
            actual_final_percentage=None
        ).all()
        actual_risk = classify_academic_risk(
            float(result.final_percentage),
            result.failed_subjects,
            policies["academic_risk_thresholds"]
        )
        for prediction in pending_predictions:
            prediction.actual_final_percentage = result.final_percentage
            prediction.actual_performance_category = classify_performance(
                float(result.final_percentage),
                policies["performance_thresholds"]
            )
            prediction.actual_risk_level = actual_risk
            updated_actual_count += 1

    db.session.commit()
    return {
        "created": created_count,
        "actuals_updated": updated_actual_count
    }
