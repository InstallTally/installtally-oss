"""The two sides every measurement joins: what we paid, and what the app saw."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class SpendRow:
    """One day of paid media, as the ad platform reports it."""

    day: date
    channel: str
    campaign: str | None
    ad: str | None
    spend: float
    impressions: int
    clicks: int
    # Installs the platform itself attributes; None when it cannot see them
    # (Meta for a restricted health app in the EU).
    platform_installs: int | None


@dataclass(frozen=True)
class OutcomeRow:
    """One day of first-party outcomes for one attribution segment.

    Comes from the app's own systems (RevenueCat), aggregated per segment
    (an attribution claim type, a campaign, an ad), never per person.
    """

    day: date
    channel: str
    segment: str
    new_customers: int
    paying_customers: int
    # The cohort is still within its conversion window.
    incomplete: bool
