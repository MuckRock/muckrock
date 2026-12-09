"""
Permission checks for third-party apps that take a callable
"""


def can_hijack(*, hijacker, hijacked):
    """Superusers may hijack any active user; only superusers can hijack other staff"""
    if not hijacked or not hijacked.is_active:
        return False
    if hijacker.is_superuser:
        return True
    if hijacked.is_staff:
        return hijacker.is_superuser
    return hijacker.is_staff and not hijacked.is_superuser
