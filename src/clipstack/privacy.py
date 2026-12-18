"""Privacy filters for sensitive clipboard hints and excluded applications."""

from __future__ import annotations

from collections.abc import Iterable

SENSITIVE_MIME_TYPES = frozenset(
    {
        "x-kde-passwordmanagerhint",
        "application/x-keepassxc-internal",
        "application/x-gnome-keyring",
        "application/x-1password-secret",
    }
)

_NON_SECRET_HINT_VALUES = frozenset({"false", "0", "no", "public"})


def is_sensitive_mime_list(
    mime_types: Iterable[str],
    hint_payload: bytes | None = None,
) -> bool:
    """Return True if clipboard targets indicate sensitive/password-manager data."""
    normalized = {m.strip().lower() for m in mime_types if m and m.strip()}
    if not normalized.intersection(SENSITIVE_MIME_TYPES):
        return False

    if "x-kde-passwordmanagerhint" in normalized and hint_payload is not None:
        decoded = hint_payload.decode("utf-8", errors="ignore").strip("\x00 \t\r\n").lower()
        if decoded in _NON_SECRET_HINT_VALUES:
            # Only non-secret if no other sensitive MIME type is present.
            other_sensitive = normalized.intersection(
                SENSITIVE_MIME_TYPES - {"x-kde-passwordmanagerhint"}
            )
            return bool(other_sensitive)

    return True


def is_excluded_app(source_app: str | None, excluded_apps: Iterable[str]) -> bool:
    """Return True if source_app matches any configured excluded app pattern."""
    if not source_app:
        return False
    source_norm = source_app.strip().lower()
    if not source_norm:
        return False
    for pattern in excluded_apps:
        pat = pattern.strip().lower()
        if pat and pat in source_norm:
            return True
    return False
