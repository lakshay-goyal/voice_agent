"""Refuse service startup with placeholder secrets outside local development.

Scan the supplied settings so new string fields follow the same policy without
maintaining a separate secret list. Errors expose field names, never values.
"""

from shared.config import Settings

INSECURE_MARKER = "change-me"
SKIP_GUARD_ENVIRONMENTS = frozenset({"local", "test"})


class InsecureSettingsError(RuntimeError):
    """The service must not start: settings still hold change-me placeholders."""


def find_insecure_secrets(settings: Settings) -> list[str]:
    """Return placeholder field names once, in their declaration order."""
    names = []
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, str) and INSECURE_MARKER in value.lower():
            names.append(name)
    return names


def ensure_secure_settings(settings: Settings) -> None:
    """Stop non-local startup until all change-me placeholders are replaced."""
    if settings.app_env.strip().lower() in SKIP_GUARD_ENVIRONMENTS:
        return
    names = find_insecure_secrets(settings)
    if names:
        raise InsecureSettingsError(
            f"refusing to start: app_env={settings.app_env!r} but these settings still hold a change-me "
            f"placeholder: {', '.join(names)}"
        )
