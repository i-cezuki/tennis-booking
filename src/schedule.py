"""Shared daily monitoring window; callers use the current JST hour."""


def is_active_hour(hour: int) -> bool:
    """Allow 04:00 inclusive through the following 01:00 exclusive."""
    return hour == 0 or 4 <= hour <= 23
