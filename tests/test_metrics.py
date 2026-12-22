from datetime import date

from fpmeasure.metrics import (
    ChannelResult,
    decide,
    evaluate_channel,
    reconcile,
    suppress_small,
    wilson_interval,
)
from fpmeasure.report import render
from fpmeasure.model import OutcomeRow, SpendRow


def spend(day, amount, installs, clicks=0):
    return SpendRow(
        day=day,
        channel="apple_ads",
        campaign="PL Demo Search",
        ad=None,
        spend=amount,
        impressions=0,
        clicks=clicks,
        platform_installs=installs,
    )


def outcome(day, segment, new, paying=0):
    return OutcomeRow(
        day=day,
        channel="apple_ads",
        segment=segment,
        new_customers=new,
        paying_customers=paying,
        incomplete=False,
    )


D1, D2 = date(2026, 10, 26), date(2026, 10, 27)


class TestSuppressSmall:
    def test_hides_counts_below_the_cell_minimum(self):
        assert suppress_small(4, minimum=5) is None
        assert suppress_small(5, minimum=5) == 5
        assert suppress_small(0, minimum=5) == 0  # an empty cell reveals nobody


class TestDecide:
    def test_scale_iterate_stop(self):
        assert decide(cpi=0.8, installs=120, ceiling=1.0, stop_above=1.3) == "scale"
        assert decide(cpi=1.2, installs=120, ceiling=1.0, stop_above=1.3) == "iterate"
        assert decide(cpi=1.5, installs=120, ceiling=1.0, stop_above=1.3) == "stop"

    def test_no_stop_before_enough_installs(self):
        assert (
            decide(cpi=1.5, installs=40, ceiling=1.0, stop_above=1.3, min_installs=100)
            == "iterate"
        )

    def test_no_decision_without_cpi(self):
        assert decide(cpi=None, installs=3, ceiling=1.0, stop_above=1.3) == (
            "insufficient_data"
        )


class TestReconcile:
    def test_ratio_of_first_party_to_platform_installs(self):
        assert reconcile(platform=40, first_party=30) == 0.75
        assert reconcile(platform=0, first_party=3) is None


class TestEvaluateChannel:
    def test_first_party_cpi_quality_and_reconciliation(self):
        result = evaluate_channel(
            name="Demo Search Ads",
            spend_rows=[spend(D1, 6.0, 8), spend(D2, 4.0, 7)],
            outcome_rows=[
                outcome(D1, "Click", 6, 1),
                outcome(D2, "Click", 4, 0),
                outcome(D1, "Organic", 40, 2),
                outcome(D2, "Organic", 60, 2),
            ],
            attributed_segments=["Click"],
            baseline_segment="Organic",
            ceiling=1.0,
            stop_above=1.3,
            min_cell=5,
        )

        assert isinstance(result, ChannelResult)
        assert result.spend == 10.0
        assert result.first_party_installs == 10
        assert result.platform_installs == 15
        assert result.cpi == 1.0
        assert result.platform_cpi == round(10 / 15, 4)
        assert result.reconciliation == round(10 / 15, 4)
        assert result.paying == 1
        assert result.paying_rate == 0.1
        assert result.baseline_paying_rate == 0.04
        assert result.quality_ratio == 2.5
        assert result.decision == "scale"

    def test_days_without_attribution_are_excluded_from_both_sides(self):
        # Before the attribution fix RevenueCat had no Click customers at all;
        # counting that spend would inflate first-party CPI.
        result = evaluate_channel(
            name="Demo Search Ads",
            spend_rows=[spend(D1, 50.0, 30), spend(D2, 4.0, 7)],
            outcome_rows=[outcome(D1, "Organic", 40), outcome(D2, "Click", 6)],
            attributed_segments=["Click"],
            baseline_segment="Organic",
            ceiling=1.0,
            stop_above=1.3,
            min_cell=5,
            attribution_since=D2,
        )

        assert result.spend == 4.0
        assert result.first_party_installs == 6

    def test_small_counts_suppress_the_ratio(self):
        result = evaluate_channel(
            name="tiny",
            spend_rows=[spend(D1, 3.0, 2)],
            outcome_rows=[outcome(D1, "Click", 2)],
            attributed_segments=["Click"],
            baseline_segment="Organic",
            ceiling=1.0,
            stop_above=1.3,
            min_cell=5,
        )

        assert result.first_party_installs is None
        assert result.cpi is None
        assert result.decision == "insufficient_data"


class TestWilsonInterval:
    def test_small_samples_get_wide_intervals(self):
        low, high = wilson_interval(3, 99)
        assert 0.009 < low < 0.011 and 0.085 < high < 0.087

    def test_no_interval_without_a_sample(self):
        assert wilson_interval(0, 0) == (None, None)


def test_report_marks_unreported_platform_installs_as_unavailable_not_suppressed():
    result = evaluate_channel(
        name="Meta",
        spend_rows=[
            SpendRow(day=D1, channel="meta", campaign="c", ad="a", spend=5.0,
                     impressions=100, clicks=4, platform_installs=None)
        ],
        outcome_rows=[],
        attributed_segments=["x"],
        baseline_segment=None,
        ceiling=2.1,
        stop_above=3.0,
    )
    from dataclasses import asdict

    markdown = render(
        {"Meta": {"channel": asdict(result), "ads": [], "ceiling": 2.1, "stop_above": 3.0}},
        min_cell=5,
    )

    assert "| 4 | n/a | 0 |" in markdown
