"""Synthetic Apple Analytics reports. No real Apple account or report evidence."""

import csv
import io
from dataclasses import asdict

import pytest

from fpmeasure.connectors.app_store import ReportError, parse_download_instance

APP = "1234567890"
STANDARD = [
    "Date",
    "App Name",
    "App Apple Identifier",
    "Download Type",
    "App Version",
    "Device",
    "Platform Version",
    "Source Type",
    "Page Type",
    "Pre-Order",
    "Territory",
    "Counts",
]
DETAIL = ["Source Info", "Campaign", "Page Title"]


def row(**changes):
    values = dict(
        zip(
            STANDARD,
            [
                "2026-10-30",
                "Orbit",
                APP,
                "First-time Download",
                "1.0",
                "iPhone",
                "iOS 26.0",
                "Web referrer",
                "Product page",
                "",
                "USA",
                "10",
            ],
            strict=True,
        )
    )
    return values | changes


def payload(rows=(), *, detailed=False, headers=None, delimiter="\t", bom=False):
    headers = headers or STANDARD + (DETAIL if detailed else [])
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=delimiter)
    writer.writerow(headers)
    writer.writerows([r.get(h, "") for h in headers] for r in rows)
    return stream.getvalue().encode("utf-8-sig" if bom else "utf-8")


def parse(data=None, **changes):
    return parse_download_instance(
        {"part-1": payload([row()]) if data is None else data},
        **(
            dict(
                app_id=APP,
                instance_id="instance-1",
                expected_segment_ids=["part-1"],
                processing_date="2026-11-01",
                variant="standard",
                granularity="DAILY",
            )
            | changes
        ),
    )


def test_download_types_remain_distinct_from_installs_and_first_opens():
    report = parse(
        payload(
            [
                row(**{"Download Type": kind})
                for kind in [
                    "First-time Download",
                    "Redownload",
                    "Manual update",
                    "Auto-update",
                    "Restore",
                ]
            ]
        )
    )
    assert [r.download_type for r in report.rows] == [
        "first_time_download",
        "redownload",
        "manual_update",
        "auto_update",
        "restore",
    ]
    assert report.metric == "app_store_download_events"
    assert report.date_basis == "event_period_start"
    assert report.privacy == "standard_aggregate"
    assert report.completeness == "not_asserted"
    assert report.app_id == APP
    assert report.processing_date == "2026-11-01"
    assert report.reported_periods == ("2026-10-30",)
    assert report.rows[0].count == 10
    assert report.rows[0].campaign is None
    assert not {"installs", "revenue", "first_opens"} & asdict(report.rows[0]).keys()


def test_detailed_campaign_counts_preserve_provider_noise_and_unknown_cells():
    report = parse(
        payload(
            [
                row(
                    **{
                        "Campaign": "launch_1",
                        "Source Info": "example.test",
                        "Counts": "6",
                    }
                ),
                row(**{"Campaign": "launch_2", "Counts": "-1"}),
                row(**{"Campaign": "launch_3", "Counts": ""}),
                row(**{"Campaign": "launch_4", "Counts": "0"}),
            ],
            detailed=True,
        ),
        variant="detailed",
    )
    assert report.privacy == "thresholded_and_noised"
    assert [r.count for r in report.rows] == [6, -1, None, 0]
    assert report.rows[0].campaign == "launch_1"
    assert report.rows[0].source_info == "example.test"
    assert report.rows[0].page_title is None
    assert report.rows[0].territory == "USA"


@pytest.mark.parametrize("delimiter", ["\t", ","])
@pytest.mark.parametrize("bom", [False, True])
def test_named_columns_reorder_and_quoted_values_survive(delimiter, bom):
    headers = list(reversed(STANDARD + DETAIL + ["Unrecognized field"]))
    campaign = 'Autumn, "launch"\tline\ntwo'
    data = payload(
        [
            row(
                **{
                    "Campaign": campaign,
                    "Pre-Order": "Yes",
                    "Download Type": "FIRST-TIME DOWNLOAD",
                    "Unrecognized field": "do-not-retain",
                }
            )
        ],
        detailed=True,
        headers=headers,
        delimiter=delimiter,
        bom=bom,
    )
    report = parse(data, variant="detailed")
    assert report.rows[0].campaign == campaign
    assert report.rows[0].download_type == "first_time_download"
    assert report.rows[0].pre_order == "Yes"  # Provider flag, no guessed coercion.
    assert "do-not-retain" not in repr(report)
    assert "Unrecognized field" not in str(asdict(report))


def test_complete_instance_requires_every_distinct_manifest_segment():
    one = payload([row()])
    two = payload([row(**{"Date": "2026-10-31", "Counts": "7"})])
    report = parse_download_instance(
        {"part-2": two, "part-1": one},
        app_id=APP,
        instance_id="instance-1",
        expected_segment_ids=["part-1", "part-2"],
        processing_date="2026-11-01",
    )
    assert len(report.rows) == 2
    assert report.reported_periods == ("2026-10-30", "2026-10-31")
    assert report.segment_ids == ("part-1", "part-2")
    assert len(report.content_sha256) == 64
    again = parse_download_instance(
        {"part-1": one, "part-2": two},
        app_id=APP,
        instance_id="instance-1",
        expected_segment_ids=["part-2", "part-1"],
        processing_date="2026-11-01",
    )
    assert again == report
    changed = parse(payload([row(**{"Counts": "11"})]))
    assert changed.content_sha256 != parse(one).content_sha256


@pytest.mark.parametrize(
    "expected",
    [[], ["part-1", "part-1"], ["part-2"], ["part-1", "part-2"], "part-1", [None]],
)
def test_incomplete_ambiguous_or_unexpected_segment_manifest_is_rejected(expected):
    with pytest.raises(ReportError):
        parse(expected_segment_ids=expected)


def test_empty_segments_do_not_certify_zero_or_complete_dates():
    report = parse(payload())
    assert report.rows == ()
    assert report.reported_periods == ()
    assert report.completeness == "not_asserted"


@pytest.mark.parametrize(
    "data,variant",
    [
        (payload([row()], detailed=True), "standard"),
        (payload([row()]), "detailed"),
        (payload([row()], headers=STANDARD + ["Campaign"]), "standard"),
        (payload([row()], headers=STANDARD[:-1] + ["Installations"]), "standard"),
        (payload([row()], headers=STANDARD + ["Date"]), "standard"),
        (payload([row()], headers=STANDARD + [""]), "standard"),
    ],
)
def test_wrong_report_family_or_variant_does_not_silently_lose_dimensions(
    data, variant
):
    with pytest.raises(ReportError):
        parse(data, variant=variant)


@pytest.mark.parametrize(
    "changes",
    [
        {"App Apple Identifier": "9999999999"},
        {"App Apple Identifier": "01234567890"},
        {"Date": "2026-11-02"},
        {"Date": "2026-02-30"},
        {"Date": "20261030"},
        {"Download Type": "New unknown type"},
        {"Download Type": ""},
    ],
)
def test_wrong_app_period_or_metric_rejects_the_whole_instance(changes):
    with pytest.raises(ReportError):
        parse(payload([row(), row(**changes)]))


def test_daily_late_corrections_are_not_confined_to_processing_month():
    report = parse(payload([row(**{"Date": "2024-02-29"})]))
    assert report.rows[0].period_start == "2024-02-29"


@pytest.mark.parametrize(
    "granularity,day,end",
    [
        ("WEEKLY", "2026-10-19", "2026-10-25"),
        ("MONTHLY", "2024-02-01", "2024-02-29"),
        ("MONTHLY", "2026-10-01", "2026-10-31"),
    ],
)
def test_weekly_and_monthly_detailed_periods_are_not_daily_counts(
    granularity, day, end
):
    report = parse(
        payload([row(**{"Date": day})], detailed=True),
        variant="detailed",
        granularity=granularity,
    )
    assert report.granularity == granularity
    assert report.rows[0].period_start == day
    assert report.rows[0].period_end == end


@pytest.mark.parametrize(
    "granularity,day,processing",
    [
        ("WEEKLY", "2026-10-20", "2026-11-01"),
        ("MONTHLY", "2026-10-02", "2026-11-01"),
        ("WEEKLY", "2026-10-26", "2026-10-30"),
        ("MONTHLY", "2026-10-01", "2026-10-30"),
    ],
)
def test_misaligned_or_unfinished_provider_period_is_rejected(
    granularity, day, processing
):
    with pytest.raises(ReportError):
        parse(
            payload([row(**{"Date": day})], detailed=True),
            variant="detailed",
            granularity=granularity,
            processing_date=processing,
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"app_id": "x"},
        {"app_id": 1234567890},
        {"app_id": "01234567890"},
        {"variant": "unknown"},
        {"granularity": "YEARLY"},
        {"granularity": "WEEKLY"},
        {"processing_date": "2026-99-01"},
        {"processing_date": "20261101"},
        {"instance_id": ""},
        {"instance_id": "../secret"},
    ],
)
def test_invalid_metadata_is_rejected(changes):
    with pytest.raises(ReportError):
        parse(**changes)


@pytest.mark.parametrize(
    "count",
    ["1.5", "1e3", "NaN", "<5", "-", " 3", "1,000", str(2**63), str(-(2**63) - 1)],
)
def test_unsupported_counts_do_not_become_zero(count):
    with pytest.raises(ReportError):
        parse(payload([row(**{"Counts": count})], detailed=True), variant="detailed")


def test_standard_negative_count_is_not_accepted_as_downloads():
    with pytest.raises(ReportError):
        parse(payload([row(**{"Counts": "-1"})]))


def test_duplicate_dimensions_across_segments_are_not_double_counted():
    for other in [
        row(),
        row(**{"Counts": "11"}),
        row(**{"Download Type": "FIRST-TIME DOWNLOAD"}),
    ]:
        with pytest.raises(ReportError):
            parse_download_instance(
                {"part-1": payload([row()]), "part-2": payload([other])},
                app_id=APP,
                instance_id="one",
                expected_segment_ids=["part-1", "part-2"],
                processing_date="2026-11-01",
            )


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xffbad",
        b"a\x00b",
        b'"unterminated',
        b"Date;App Name;Counts\n",
        b"\x1f\x8bgzip",
    ],
)
def test_malformed_encoding_csv_or_compressed_input_fails_safely(data):
    with pytest.raises(ReportError):
        parse(data)


def test_shape_bounds_and_safe_errors(monkeypatch):
    from fpmeasure.connectors import app_store

    marker = "do-not-echo-cell"
    for data in [
        payload([row(**{"Counts": marker})]),
        payload([row()], headers=STANDARD + [marker] * 70),
        payload([row(**{"App Name": marker * 200})]),
    ]:
        with pytest.raises(ReportError) as caught:
            parse(data)
        assert marker not in str(caught.value)
    monkeypatch.setattr(app_store, "MAX_ROWS", 1)
    with pytest.raises(ReportError):
        parse(payload([row(), row(**{"Date": "2026-10-31"})]))
    monkeypatch.setattr(app_store, "MAX_BYTES", 5)
    with pytest.raises(ReportError):
        parse()


def test_header_fields_are_bounded_even_when_the_column_is_ignored():
    with pytest.raises(ReportError):
        parse(payload([row()], headers=STANDARD + ["x" * 2049]))


def test_aggregate_instance_limits_apply_across_individually_valid_segments(
    monkeypatch,
):
    from fpmeasure.connectors import app_store

    kwargs = dict(
        app_id=APP,
        instance_id="bounded",
        expected_segment_ids=["a", "b"],
        processing_date="2026-11-01",
    )
    parts = {"a": payload([row()]), "b": payload([row(**{"Date": "2026-10-31"})])}
    monkeypatch.setattr(
        app_store, "MAX_INSTANCE_BYTES", max(map(len, parts.values())) + 1
    )
    with pytest.raises(ReportError, match="size"):
        parse_download_instance(parts, **kwargs)
    monkeypatch.setattr(app_store, "MAX_INSTANCE_BYTES", 1_000_000)
    monkeypatch.setattr(app_store, "MAX_ROWS", 1)
    with pytest.raises(ReportError, match="rows"):
        parse_download_instance(parts, **kwargs)
    monkeypatch.setattr(app_store, "MAX_SEGMENTS", 1)
    with pytest.raises(ReportError, match="manifest"):
        parse_download_instance(parts, **kwargs)
