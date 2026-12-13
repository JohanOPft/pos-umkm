"""Reusable audit logging helpers. Never persist password or PIN values."""
from collections.abc import Mapping

from core.models import ActivityLog


SENSITIVE_KEY_PARTS = ("password", "passwd", "passphrase", "sandi", "pin")
REDACTED = "[DIHAPUS]"


def _safe_changes(value):
    if isinstance(value, Mapping):
        safe = {}
        for key, item in value.items():
            key_text = str(key)
            normalized_key = "".join(character for character in key_text.lower() if character.isalnum())
            if any(part in normalized_key for part in SENSITIVE_KEY_PARTS):
                safe[key_text] = REDACTED
            else:
                safe[key_text] = _safe_changes(item)
        return safe
    if isinstance(value, (list, tuple)):
        return [_safe_changes(item) for item in value]
    return value


def log_activity(*, user, activity, object_type="", object_id="", changes=None):
    """Create an audit entry for a successful action.

    Call from business views/services with a short action label and structured
    changes. Sensitive values under password/PIN keys are always redacted.
    """
    if not activity or not str(activity).strip():
        raise ValueError("Aktivitas wajib diisi.")

    authenticated_user = user if getattr(user, "is_authenticated", False) else None
    return ActivityLog.objects.create(
        user=authenticated_user,
        actor_username=authenticated_user.get_username() if authenticated_user else "",
        activity=str(activity).strip()[:100],
        object_type=str(object_type or "")[:100],
        object_id=str(object_id or "")[:100],
        changes=_safe_changes(changes or {}),
    )
