"""Definitions used by later dashboard views."""


def conversion_rate(form_starts: int, sessions: int) -> float | None:
    """GA4 form-start events / LP sessions; None when sessions are zero."""
    if form_starts < 0 or sessions < 0:
        raise ValueError("Counts must be nonnegative")
    return form_starts / sessions if sessions else None


def target_achievement(applications: int, target_applications: int) -> float | None:
    """Application-system actuals / term target; None when target is zero."""
    if applications < 0 or target_applications < 0:
        raise ValueError("Counts must be nonnegative")
    return applications / target_applications if target_applications else None
