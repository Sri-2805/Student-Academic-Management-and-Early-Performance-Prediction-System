from extensions import db
from models.notification import Notification


def queue_notification(user, notification_type, title, message, parent_email=None):
    db.session.add(Notification(
        user_id=user.id,
        notification_type=notification_type,
        title=title,
        message=message,
        delivery_channel="in_app",
        delivery_status="queued"
    ))
    if parent_email:
        db.session.add(Notification(
            recipient_email=parent_email,
            notification_type=notification_type,
            title=title,
            message=message,
            delivery_channel="email",
            delivery_status="queued"
        ))
