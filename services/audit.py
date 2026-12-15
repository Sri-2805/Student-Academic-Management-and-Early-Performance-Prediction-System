from flask import has_request_context, request
from flask_login import current_user

from extensions import db
from models.audit_log import AuditLog


def record_audit(action, entity_type, entity_id=None, details=None):
    actor_id = None
    ip_address = None

    if has_request_context():
        if current_user.is_authenticated:
            actor_id = current_user.id
        ip_address = request.remote_addr

    db.session.add(AuditLog(
        actor_user_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        details=details or {},
        ip_address=ip_address
    ))
