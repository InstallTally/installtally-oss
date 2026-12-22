"""Synthetic Play export fixtures; these do not certify access to a real report."""

import codecs
import csv
import io
from dataclasses import asdict
from decimal import Decimal

import pytest

from fpmeasure.connectors.google_play import ReportError, parse_store_performance

PACKAGE = "com.example.orbit"
BASE = ["Date", "Package name"]
METRICS = [
    "Store listing acquisitions",
    "Store listing visitors",
    "Store listing conversion rate",
]
DIMENSIONS = {
    "country": ["Country"],
    "traffic_source": ["Traffic source", "Search term", "UTM source", "UTM campaign"],
}


def payload(rows, *, breakdown="traffic_source", headers=None, encoding="utf-16"):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(headers or BASE + DIMENSIONS[breakdown] + METRICS)
    writer.writerows(rows)
    return stream.getvalue().encode(encoding)


def row(**changes):
    values = dict(
        day="2026-10-01",
        package=PACKAGE,
        traffic="Third-party referrals",
        search="",
        source="newsletter",
        campaign="autumn",
        acquisitions="12",
        visitors="120",
        rate="0.1",
    )
    values.update(changes)
    return list(values.values())


def parse(data, **changes):
    return parse_store_performance(
        data,
        **(
            dict(package_name=PACKAGE, month="2026-10", breakdown="traffic_source")
            | changes
        ),
    )


def test_utf16_export_preserves_metrics_and_visit_cohort_semantics():
    report = parse(payload([row(campaign='October, "launch"')]))
    assert report.package_name == PACKAGE
    assert report.month == "2026-10"
    assert report.breakdown == "traffic_source"
    assert report.metric == "store_listing_acquisitions"
    assert report.date_basis == "store_listing_visit_date"
    assert report.rows[0].day == "2026-10-01"
    assert report.rows[0].utm_campaign == 'October, "launch"'
    assert report.rows[0].acquisitions == 12
    assert report.rows[0].visitors == 120
    assert report.rows[0].conversion_rate == Decimal("0.1")
    assert report.rows[0].country is None
    assert "installs" not in asdict(report.rows[0])
    assert "revenue" not in asdict(report.rows[0])


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_supported_encodings_and_reordered_extra_columns(encoding):
    headers = BASE + DIMENSIONS["traffic_source"] + METRICS + ["Future column"]
    values = row() + ["ignored-private-value"]
    report = parse(
        payload(
            [list(reversed(values))], headers=list(reversed(headers)), encoding=encoding
        )
    )
    assert report.rows[0].acquisitions == 12
    assert "ignored-private-value" not in repr(report)
    assert "Future column" not in repr(report)


def test_utf16_big_endian_bom():
    data = codecs.BOM_UTF16_BE + payload([row()], encoding="utf-16-be")
    assert parse(data).rows[0].acquisitions == 12


@pytest.mark.parametrize("country_header", ["Country", "Country/region"])
def test_country_breakdown_stays_separate_and_does_not_invent_utm(country_header):
    data = payload(
        [["2026-10-01", PACKAGE, "UK", "12", "120", "0.1"]],
        headers=BASE + [country_header] + METRICS,
    )
    report = parse(data, breakdown="country")
    assert report.breakdown == "country"
    assert report.rows[0].country == "UK"  # provider label, not silently ISO-normalized
    assert report.rows[0].traffic_source is None
    assert report.rows[0].utm_campaign is None
    with pytest.raises(ReportError, match="columns"):
        parse(data)


def test_other_is_a_provider_bucket_and_empty_counts_are_unknown_not_zero():
    report = parse(
        payload(
            [
                row(source="Other", campaign="Other", acquisitions="", rate=""),
                row(day="2026-10-02", acquisitions="0", visitors="0", rate=""),
                row(day="2026-10-03", acquisitions="", visitors="", rate=""),
            ]
        )
    )
    assert report.rows[0].utm_source == report.rows[0].utm_campaign == "Other"
    assert report.rows[0].acquisitions is None
    assert report.rows[0].conversion_rate is None
    assert report.rows[1].acquisitions == 0
    assert report.rows[2].visitors is None
    assert report.rows[0].search_term is None


def test_empty_month_is_not_fabricated_zero_coverage():
    report = parse(payload([]))
    assert report.rows == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"package": "com.someone.else"},
        {"day": "2026-11-01"},
        {"day": "2026-10-32"},
        {"day": "20261001"},
        {"day": "2026-1-01"},
    ],
)
def test_mixed_app_or_invalid_reporting_period_aborts_entire_snapshot(changes):
    with pytest.raises(ReportError):
        parse(payload([row(), row(**changes)]))


@pytest.mark.parametrize(
    "value", ["-1", "1.5", "1e2", "1,000", "NaN", "-", "<5", " 12", str(2**63)]
)
def test_unsupported_count_forms_are_not_silently_coerced(value):
    with pytest.raises(ReportError, match="count"):
        parse(payload([row(acquisitions=value)]))


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-0.1", "1.1", "10%", "0,1"])
def test_nonfinite_or_invalid_conversion_rate_is_rejected(value):
    with pytest.raises(ReportError, match="rate"):
        parse(payload([row(rate=value)]))


def test_duplicate_dimension_rows_are_rejected_even_if_identical():
    with pytest.raises(ReportError, match="Duplicate"):
        parse(payload([row(), row()]))
    with pytest.raises(ReportError, match="Duplicate"):
        parse(payload([row(), row(acquisitions="13")]))
    assert len(parse(payload([row(), row(source="another")])).rows) == 2


def test_click_export_is_never_accepted_as_acquisitions():
    headers = (
        BASE
        + DIMENSIONS["traffic_source"]
        + ["Unique user Install Clicks", "Store listing visitors", "Click-through Rate"]
    )
    with pytest.raises(ReportError, match="columns"):
        parse(payload([row()], headers=headers))


def test_combined_or_ambiguous_breakdown_is_rejected():
    for additional in ["Country", "Country/region", "Date"]:
        with pytest.raises(ReportError, match="columns"):
            parse(
                payload(
                    [row() + ["US"]],
                    headers=BASE
                    + DIMENSIONS["traffic_source"]
                    + METRICS
                    + [additional],
                )
            )


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff\xfe\x00",
        b"\xffbad",
        b"Date\x00,Package name\x00\n",
        b'Date,Package name\n"unterminated',
    ],
)
def test_invalid_encoding_and_csv_are_rejected(data):
    with pytest.raises(ReportError):
        parse(data)


def test_short_and_overlong_rows_do_not_shift_dimensions():
    for values in [row()[:-1], row() + ["unheaded"]]:
        with pytest.raises(ReportError, match="columns"):
            parse(payload([values]))


def test_error_does_not_echo_provider_text_or_package():
    secret = "fixture-sensitive-provider-cell"
    with pytest.raises(ReportError) as caught:
        parse(payload([row(acquisitions=secret)]))
    assert secret not in str(caught.value)
    assert PACKAGE not in str(caught.value)


@pytest.mark.parametrize(
    "options",
    [
        {"package_name": ""},
        {"package_name": "../../someone"},
        {"month": "2026-1"},
        {"month": "2026-13"},
        {"month": "202610"},
        {"breakdown": "all"},
    ],
)
def test_invalid_source_binding_options_are_rejected(options):
    with pytest.raises(ReportError):
        parse(payload([row()]), **options)


def test_parser_bounds_payload_rows_and_fields(monkeypatch):
    from fpmeasure.connectors import google_play

    data = payload([row(), row(day="2026-10-02")])
    monkeypatch.setattr(google_play, "MAX_BYTES", 10)
    with pytest.raises(ReportError, match="size"):
        parse(data)
    monkeypatch.setattr(google_play, "MAX_BYTES", 100000)
    monkeypatch.setattr(google_play, "MAX_ROWS", 1)
    with pytest.raises(ReportError, match="rows"):
        parse(data)
    monkeypatch.setattr(google_play, "MAX_ROWS", 100)
    with pytest.raises(ReportError, match="field"):
        parse(payload([row(campaign="x" * 2049)]))


def test_column_names_follow_field_limits_even_in_empty_reports():
    with pytest.raises(ReportError, match="field"):
        parse(
            payload(
                [], headers=BASE + DIMENSIONS["traffic_source"] + METRICS + ["x" * 2049]
            )
        )


def test_truncated_quoted_row_never_returns_a_partial_report():
    data = payload([row()], encoding="utf-8") + b'"2026-10-02'
    with pytest.raises(ReportError, match="CSV"):
        parse(data)
