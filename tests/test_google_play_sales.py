"""Estimated sales reports cover a whole developer account. Only daily sums for one app may leave the parser."""

import csv
import io
import zipfile
from decimal import Decimal

import pytest

from fpmeasure.connectors import google_play_sales
from fpmeasure.connectors.google_play import ReportError
from fpmeasure.connectors.google_play_sales import SalesRow, parse_sales

PACKAGE = "com.example.app"
COLUMNS = [
    "Order Number", "Order Charged Date", "Order Charged Timestamp", "Financial Status", "Device Model",
    "Product Title", "Package ID", "Product Type", "SKU ID", "Currency of Sale", "Item Price", "Taxes Collected",
    "Charged Amount", "City of Buyer", "State of Buyer", "Postcode of Buyer", "Country of Buyer",
]


def order(**changes):
    return dict.fromkeys(COLUMNS, "") | {
        "Order Number": "GPA.1111-2222-3333-44444", "Order Charged Date": "2026-11-03",
        "Order Charged Timestamp": "1793700000", "Financial Status": "Charged", "Device Model": "secret-device",
        "Product Title": "Premium", "Package ID": PACKAGE, "Product Type": "subscription", "SKU ID": "premium",
        "Currency of Sale": "PLN", "Item Price": "20.00", "Taxes Collected": "4.60", "Charged Amount": "24.60",
        "City of Buyer": "Secretville", "State of Buyer": "Secretstate", "Postcode of Buyer": "00-999",
        "Country of Buyer": "PL",
    } | changes


def table(*rows, columns=COLUMNS):
    out = io.StringIO()
    writer = csv.DictWriter(out, columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def packed(text, name="salesreport_202611.csv", encoding="utf-8", **more):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text.encode(encoding))
        for extra, content in more.items():
            archive.writestr(extra + ".csv", content)
    return out.getvalue()


def parse(*rows, **kwargs):
    return parse_sales(packed(table(*rows, **kwargs)), package_name=PACKAGE, month="2026-11")


def test_adds_up_orders_per_day_and_currency_without_tax():
    report = parse(
        order(), order(**{"Item Price": "5.50"}),
        order(**{"Order Charged Date": "2026-11-04", "Currency of Sale": "EUR", "Item Price": "3"}),
    )
    assert report.rows == (
        SalesRow("2026-11-03", "PLN", 2, 0, 0, Decimal("25.50"), Decimal(0)),
        SalesRow("2026-11-04", "EUR", 1, 0, 0, Decimal("3"), Decimal(0)),
    )


@pytest.mark.parametrize("amount", ["20.00", "-20.00"])
@pytest.mark.parametrize("status", ["Refund", "refunded", "Partial refund", "PARTIAL_REFUND"])
def test_a_refund_is_money_back_whichever_sign_the_report_uses(status, amount):
    row = parse(order(), order(**{"Financial Status": status, "Item Price": amount})).rows[0]
    assert (row.orders, row.refunds, row.sales, row.refunded) == (1, 1, Decimal("20.00"), Decimal("20.00"))


@pytest.mark.parametrize("charged,tax", [("-9.36", "-1.36"), ("9.36", "1.36"), ("-8", "")])
@pytest.mark.parametrize("status", ["Partial refund", "PARTIAL_REFUND", "Partially refunded"])
def test_partial_refund_counts_only_the_returned_net_amount(charged, tax, status):
    row, = parse(order(), order(**{"Financial Status": status, "Charged Amount": charged,
                                   "Taxes Collected": tax})).rows
    assert (row.sales, row.refunded, row.refunds) == (Decimal("20"), Decimal("8"), 1)


@pytest.mark.parametrize("charged,tax", [("", "0"), ("?", "0"), ("-2", "-3"), ("-4", "wrong"), ("-4", "1")])
def test_invalid_partial_refund_is_not_replaced_by_the_full_price(charged, tax):
    with pytest.raises(ReportError):
        parse(order(**{"Financial Status": "Partial refund", "Charged Amount": charged, "Taxes Collected": tax}))


def test_partial_refund_requires_charged_amount_but_tax_column_is_optional():
    refund = order(**{"Financial Status": "Partial refund", "Charged Amount": "-3.75"})
    with pytest.raises(ReportError):
        parse(refund, columns=[c for c in COLUMNS if c != "Charged Amount"])
    assert parse(refund, columns=[c for c in COLUMNS if c != "Taxes Collected"]).rows[0].refunded == Decimal("3.75")


def test_a_refund_keeps_its_own_day_even_from_an_earlier_month():
    report = parse(order(**{"Financial Status": "Refund", "Order Charged Date": "2026-10-30"}))
    assert [(row.day, row.refunds) for row in report.rows] == [("2026-10-30", 1)]


def test_an_unknown_status_is_counted_and_never_guessed():
    report = parse(order(), order(**{"Financial Status": "Chargeback pending", "Item Price": "?"}))
    assert [(row.orders, row.unknown, row.sales) for row in report.rows] == [(1, 1, Decimal("20.00"))]


def test_other_apps_of_the_account_leave_no_trace():
    other = order(**{"Package ID": "com.example.other", "Financial Status": "Strange", "Currency of Sale": "?", "Item Price": "?"})
    report = parse(order(), other)
    assert len(report.rows) == 1 and report.rows[0].unknown == 0
    assert "other" not in repr(report)


def test_order_numbers_devices_countries_and_addresses_never_leave_the_parser():
    text = repr(parse(order()))
    for private in ("GPA.", "secret-device", "Secretville", "Secretstate", "00-999", "'PL'"):
        assert private not in text


def test_errors_never_quote_the_report():
    with pytest.raises(ReportError) as error:
        parse(order(**{"Item Price": "Secretville"}))
    assert "Secretville" not in str(error.value)
    assert error.value.__cause__ is None


def test_thousands_separators():
    assert parse(order(**{"Currency of Sale": "IDR", "Item Price": "1,599,000.00"})).rows[0].sales == Decimal("1599000.00")


def test_extra_columns_and_the_older_name_of_the_app_column_are_accepted():
    columns = ["New Column"] + ["Product ID" if name == "Package ID" else name for name in COLUMNS]
    report = parse(order(**{"Product ID": PACKAGE, "New Column": "x"}), columns=columns)
    assert report.rows[0].orders == 1


def test_a_month_without_orders_is_an_empty_report():
    assert parse().rows == ()


def test_an_empty_line_is_not_an_order():
    data = packed(table(order()) + "\r\n")
    assert parse_sales(data, package_name=PACKAGE, month="2026-11").rows[0].orders == 1


def test_reads_utf_16_and_a_byte_order_mark():
    for encoding in ("utf-16", "utf-8-sig"):
        data = packed(table(order()), encoding=encoding)
        assert parse_sales(data, package_name=PACKAGE, month="2026-11").rows[0].orders == 1


@pytest.mark.parametrize("changes", [
    {"Item Price": ""}, {"Item Price": "1,59"}, {"Item Price": "-1.00"}, {"Item Price": "NaN"},
    {"Currency of Sale": "zł"}, {"Order Charged Date": "Nov 3, 2026"}, {"Order Charged Date": "2026-12-01"},
    {"Order Charged Date": "2026-11-31"},
])
def test_a_row_of_this_app_that_cannot_be_read_stops_the_import(changes):
    with pytest.raises(ReportError):
        parse(order(**changes))


@pytest.mark.parametrize("missing", ["Package ID", "Financial Status", "Order Charged Date", "Item Price", "Currency of Sale"])
def test_a_missing_column_stops_the_import(missing):
    with pytest.raises(ReportError):
        parse(order(), columns=[name for name in COLUMNS if name != missing])


def test_both_names_of_the_app_column_at_once_are_refused():
    with pytest.raises(ReportError):
        parse(order(**{"Product ID": PACKAGE}), columns=COLUMNS + ["Product ID"])


def test_refuses_archives_that_are_not_one_sales_file():
    for data in (b"", b"not a zip", packed(table(order()), more=table(order())), packed(table(order()), name="../sales.txt")):
        with pytest.raises(ReportError):
            parse_sales(data, package_name=PACKAGE, month="2026-11")


def test_a_damaged_archive_gives_no_partial_result():
    data = bytearray(packed(table(*[order()] * 500)))
    data[120] ^= 0xFF
    with pytest.raises(ReportError):
        parse_sales(bytes(data), package_name=PACKAGE, month="2026-11")


def test_unpacked_size_and_rows_are_limited(monkeypatch):
    data = packed(table(*[order()] * 50))
    monkeypatch.setattr(google_play_sales, "MAX_ROWS", 49)
    with pytest.raises(ReportError):
        parse_sales(data, package_name=PACKAGE, month="2026-11")
    monkeypatch.undo()
    monkeypatch.setattr(google_play_sales, "MAX_UNPACKED", 1000)
    with pytest.raises(ReportError):
        parse_sales(data, package_name=PACKAGE, month="2026-11")


@pytest.mark.parametrize("package, month", [("../x", "2026-11"), (PACKAGE, "2026-13"), (PACKAGE, "202611"), (None, "2026-11")])
def test_refuses_an_invalid_app_or_month(package, month):
    with pytest.raises(ReportError):
        parse_sales(packed(table(order())), package_name=package, month=month)
