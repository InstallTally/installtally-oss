"""Joins spend with first-party outcomes into decisions, aggregate-only.

Privacy: every count is aggregated over a channel/segment and a date range,
and counts below `min_cell` are suppressed before any ratio is computed, so a
report never singles out a person. Nothing here is sent to an ad platform;
the output is a decision a human or the platform's management API applies.
"""

from dataclasses import dataclass
from datetime import date

from fpmeasure.model import OutcomeRow, SpendRow


def suppress_small(count: int, *, minimum: int) -> int | None:
    """Hide counts of 1..minimum-1; zero reveals nobody and stays visible."""
    return None if 0 < count < minimum else count


def reconcile(*, platform: int | None, first_party: int | None) -> float | None:
    """First-party installs as a share of what the platform reports."""
    if not platform or first_party is None:
        return None
    return round(first_party / platform, 4)


def decide(
    *,
    cpi: float | None,
    installs: int | None,
    ceiling: float,
    stop_above: float,
    min_installs: int = 100,
) -> str:
    """scale at or under the LTV ceiling, stop above `stop_above` once there
    are enough installs to trust it, otherwise iterate on creatives."""
    if cpi is None or installs is None:
        return "insufficient_data"
    if cpi <= ceiling:
        return "scale"
    if cpi > stop_above and installs >= min_installs:
        return "stop"
    return "iterate"


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    """95% Wilson score interval for a rate; honest for small samples."""
    if n <= 0:
        return (None, None)
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    margin = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denominator
    return (round(max(0.0, centre - margin), 4), round(min(1.0, centre + margin), 4))


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


@dataclass(frozen=True)
class ChannelResult:
    name: str
    since: date | None
    until: date | None
    spend: float
    clicks: int
    platform_installs: int | None
    first_party_installs: int | None
    paying: int | None
    cpi: float | None
    platform_cpi: float | None
    reconciliation: float | None
    paying_rate: float | None
    paying_rate_low: float | None
    paying_rate_high: float | None
    baseline_paying_rate: float | None
    quality_ratio: float | None
    paying_incomplete: bool
    decision: str


def evaluate_channel(
    *,
    name: str,
    spend_rows: list[SpendRow],
    outcome_rows: list[OutcomeRow],
    attributed_segments: list[str],
    baseline_segment: str | None,
    ceiling: float,
    stop_above: float,
    min_cell: int = 5,
    min_installs: int = 100,
    attribution_since: date | None = None,
) -> ChannelResult:
    """`attribution_since` drops days before first-party attribution worked
    from both sides, so spend without measurable outcomes is not counted."""

    def in_window(day: date) -> bool:
        return attribution_since is None or day >= attribution_since

    spend_rows = [r for r in spend_rows if in_window(r.day)]
    outcome_rows = [r for r in outcome_rows if in_window(r.day)]

    spend = round(sum(r.spend for r in spend_rows), 2)
    clicks = sum(r.clicks for r in spend_rows)
    reported = [r.platform_installs for r in spend_rows if r.platform_installs is not None]
    platform_installs = sum(reported) if reported else None

    attributed = [r for r in outcome_rows if r.segment in attributed_segments]
    installs = suppress_small(sum(r.new_customers for r in attributed), minimum=min_cell)
    paying_total = sum(r.paying_customers for r in attributed)
    paying = paying_total if installs is not None else None

    baseline = [r for r in outcome_rows if r.segment == baseline_segment]
    baseline_new = sum(r.new_customers for r in baseline)
    baseline_paying = sum(r.paying_customers for r in baseline)

    cpi = round(spend / installs, 4) if installs else None
    paying_rate = _rate(paying, installs) if installs and paying is not None else None
    baseline_rate = (
        _rate(baseline_paying, baseline_new) if baseline_new >= min_cell else None
    )
    quality = (
        round(paying_rate / baseline_rate, 4)
        if paying_rate is not None and baseline_rate
        else None
    )
    days = sorted({r.day for r in spend_rows} | {r.day for r in outcome_rows})
    low, high = (
        wilson_interval(paying, installs) if installs and paying is not None else (None, None)
    )

    return ChannelResult(
        name=name,
        since=days[0] if days else None,
        until=days[-1] if days else None,
        spend=spend,
        clicks=clicks,
        platform_installs=platform_installs,
        first_party_installs=installs,
        paying=paying,
        cpi=cpi,
        platform_cpi=round(spend / platform_installs, 4) if platform_installs else None,
        reconciliation=reconcile(platform=platform_installs, first_party=installs),
        paying_rate=paying_rate,
        paying_rate_low=low,
        paying_rate_high=high,
        baseline_paying_rate=baseline_rate,
        quality_ratio=quality,
        paying_incomplete=any(r.incomplete for r in attributed),
        decision=decide(
            cpi=cpi,
            installs=installs,
            ceiling=ceiling,
            stop_above=stop_above,
            min_installs=min_installs,
        ),
    )
