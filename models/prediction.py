from datetime import datetime, timezone

from extensions import db


class ModelVersion(db.Model):
    __tablename__ = "model_versions"

    id = db.Column(db.Integer, primary_key=True)
    version = db.Column(db.String(80), unique=True, nullable=False)
    task = db.Column(db.String(40), nullable=False)
    algorithm = db.Column(db.String(80), nullable=False)
    feature_names = db.Column(db.JSON, nullable=False)
    evaluation_metrics = db.Column(db.JSON, nullable=False)
    target_definition = db.Column(db.String(500), nullable=False)
    artifact_path = db.Column(db.String(500), nullable=False)
    dataset_version = db.Column(db.String(120), nullable=False)
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    trained_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    predictions = db.relationship("PredictionHistory", back_populates="model_version")

    __table_args__ = (
        db.Index("ix_model_version_active", "is_active", "trained_at"),
    )


class PredictionHistory(db.Model):
    __tablename__ = "prediction_history"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.id", ondelete="RESTRICT"),
        nullable=False
    )
    period_id = db.Column(
        db.Integer,
        db.ForeignKey("academic_periods.id", ondelete="RESTRICT"),
        nullable=False
    )
    model_version_id = db.Column(
        db.Integer,
        db.ForeignKey("model_versions.id", ondelete="RESTRICT"),
        nullable=False
    )
    stage = db.Column(db.String(12), nullable=False)
    checkpoint_percent = db.Column(db.Integer, nullable=False)
    predicted_final_percentage = db.Column(db.Numeric(5, 2), nullable=False)
    predicted_performance_category = db.Column(db.String(20), nullable=False)
    predicted_risk_level = db.Column(db.String(20), nullable=False)
    pass_probability = db.Column(db.Numeric(5, 2), nullable=False)
    risk_probability = db.Column(db.Numeric(5, 2), nullable=False)
    confidence = db.Column(db.Numeric(5, 2), nullable=False)
    feature_snapshot = db.Column(db.JSON, nullable=False)
    explanation = db.Column(db.JSON, nullable=False)
    actual_final_percentage = db.Column(db.Numeric(5, 2))
    actual_performance_category = db.Column(db.String(20))
    actual_risk_level = db.Column(db.String(20))
    predicted_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    student = db.relationship("Student", backref="predictions")
    period = db.relationship("AcademicPeriod", back_populates="predictions")
    model_version = db.relationship("ModelVersion", back_populates="predictions")
    alerts = db.relationship("AcademicAlert", back_populates="prediction")

    __table_args__ = (
        db.CheckConstraint(
            "stage IN ('early', 'mid', 'late')",
            name="ck_prediction_stage"
        ),
        db.CheckConstraint(
            "(stage = 'early' AND checkpoint_percent BETWEEN 1 AND 33) OR "
            "(stage = 'mid' AND checkpoint_percent BETWEEN 34 AND 66) OR "
            "(stage = 'late' AND checkpoint_percent BETWEEN 67 AND 99)",
            name="ck_prediction_checkpoint"
        ),
        db.CheckConstraint(
            "predicted_final_percentage >= 0 AND predicted_final_percentage <= 100",
            name="ck_prediction_final_percentage"
        ),
        db.CheckConstraint(
            "pass_probability >= 0 AND pass_probability <= 100",
            name="ck_prediction_pass_probability"
        ),
        db.CheckConstraint(
            "risk_probability >= 0 AND risk_probability <= 100",
            name="ck_prediction_risk_probability"
        ),
        db.CheckConstraint(
            "confidence >= 0 AND confidence <= 100",
            name="ck_prediction_confidence"
        ),
        db.Index("ix_prediction_student_period", "student_id", "period_id", "predicted_at"),
        db.Index("ix_prediction_period_stage", "period_id", "stage", "predicted_at"),
    )
