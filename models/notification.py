from datetime import datetime, timezone

from extensions import db


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE")
    )
    recipient_email = db.Column(db.String(150))
    notification_type = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    delivery_channel = db.Column(db.String(12), default="in_app", nullable=False)
    delivery_status = db.Column(db.String(12), default="queued", nullable=False)
    read_at = db.Column(db.DateTime)
    created_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        nullable=False
    )

    user = db.relationship("User", backref="notifications")

    __table_args__ = (
        db.CheckConstraint(
            "delivery_channel IN ('in_app', 'email')",
            name="ck_notification_channel"
        ),
        db.CheckConstraint(
            "delivery_status IN ('queued', 'sent', 'failed', 'read')",
            name="ck_notification_delivery_status"
        ),
        db.Index("ix_notification_user_read", "user_id", "read_at", "created_at"),
    )
