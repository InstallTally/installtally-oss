import json
import re

import pytest

from fpmeasure.cli import main
from fpmeasure.view import entry, load_runs, render_view, write_view

CH = {"currency": "EUR", "ceiling": 1.0, "stop_above": 1.3, "min_cell": 5}


def result(**overrides):
    base = {
        "name": "PL - Brand",
        "since": "2026-10-24",
        "until": "2026-10-29",
        "spend": 81.38,
        "clicks": 236,
        "platform_installs": 128,
        "first_party_installs": 99,
        "paying": 3,
        "cpi": 0.822,
        "platform_cpi": 0.6358,
        "reconciliation": 0.7734,
        "paying_rate": 0.0303,
        "paying_rate_low": 0.0104,
        "paying_rate_high": 0.0853,
        "baseline_paying_rate": 0.0243,
        "quality_ratio": 1.2469,
        "paying_incomplete": True,
        "decision": "scale",
    }
    return {**base, **overrides}


def channel(name="Apple Ads PL", ads=(), days=(), **overrides):
    return {
        "channel": result(name=name, **overrides),
        "ads": list(ads),
        "days": list(days),
        "ceiling": 1.0,
        "stop_above": 1.3,
        "currency": "EUR",
        "note": "Instalacje to dolna granica.",
        "min_cell": 5,
        "min_installs": 100,
    }


def write_runs(tmp_path, runs: dict) -> list[dict]:
    for run, results in runs.items():
        (tmp_path / run).mkdir()
        (tmp_path / run / "results.json").write_text(json.dumps(results))
    return load_runs(tmp_path)


@pytest.mark.parametrize(
    ("decision", "verdict", "glyph"),
    [
        ("scale", "skaluj", "▲"),
        ("iterate", "popraw kreacje", "◆"),
        ("stop", "wyłącz", "■"),
        ("insufficient_data", "za wcześnie", "○"),
    ],
)
def test_every_decision_reads_as_a_polish_word_with_a_glyph(decision, verdict, glyph):
    shown = entry(result(decision=decision), **CH)
    assert (shown["verdict"], shown["glyph"]) == (verdict, glyph)


def test_a_measurement_mismatch_puts_the_decision_on_hold():
    shown = entry(result(reconciliation=1.4297), **CH)
    assert (shown["verdict"], shown["glyph"], shown["on_hold"]) == ("sprawdź pomiar", "!", True)
    assert "1,43×" in shown["advice"]


def test_advice_is_one_sentence_with_the_cost_and_the_limit():
    assert entry(result(), **CH)["advice"] == "0,82 € za instalację, limit 1,00 €"
    assert entry(result(decision="iterate", cpi=1.2), **CH)["advice"] == "1,20 € za instalację, powyżej limitu 1,00 €"
    assert (
        entry(result(decision="stop", cpi=1.6), **CH)["advice"]
        == "1,60 € za instalację, powyżej progu wyłączenia 1,30 €"
    )
    none = result(decision="insufficient_data", cpi=None, first_party_installs=0, reconciliation=None, platform_installs=None)
    assert entry(none, **CH)["advice"] == "brak przypisanych instalacji"
    few = result(decision="insufficient_data", cpi=None, first_party_installs=None, reconciliation=None)
    assert entry(few, **CH)["advice"] == "za mało instalacji, żeby ocenić"


def test_numbers_use_polish_formatting_and_hide_small_counts():
    shown = entry(result(first_party_installs=None, paying=None), **{**CH, "currency": "PLN"})
    assert shown["spend_text"] == "81 zł"
    assert shown["cpi_text"] == "0,82 zł"
    assert shown["installs_text"] == "<5"
    assert entry(result(first_party_installs=0), **CH)["installs_text"] == "0"


def test_match_with_the_platform_is_explained_in_words():
    assert entry(result(), **CH)["match_text"] == "nasze: 99, platformy: 128 (77%), w normie"
    assert "sprawdź pomiar" in entry(result(reconciliation=1.43, first_party_installs=183), **CH)["match_text"]
    assert (
        entry(result(platform_installs=None, reconciliation=None), **CH)["match_text"]
        == "platforma nie podaje liczby instalacji"
    )


def test_paying_compared_with_unattributed_installs_only_claims_a_clear_gap():
    assert entry(result(), **CH)["paying_vs_text"] == "bez wyraźnej różnicy"
    clear = result(paying_rate=0.12, paying_rate_low=0.09, paying_rate_high=0.15, quality_ratio=4.9)
    assert entry(clear, **CH)["paying_vs_text"] == "wyraźnie więcej niż bez przypisania"


def test_channels_lead_with_what_to_stop_and_variants_follow_their_primary(tmp_path):
    runs = write_runs(
        tmp_path,
        {
            "2026-10-30": {
                "za wcześnie": channel("za wcześnie", decision="insufficient_data", cpi=None, spend=50.0),
                "skaluj": channel("skaluj", spend=5.0),
                "wariant": {**channel("wariant"), "variant_of": "skaluj"},
                "sprawdź": channel("sprawdź", reconciliation=1.43),
                "popraw": channel("popraw", decision="iterate"),
                "wyłącz": channel("wyłącz", decision="stop"),
            }
        },
    )
    order = [(c["name"], c["variant"]) for c in runs[0]["channels"]]
    assert order == [
        ("wyłącz", False),
        ("popraw", False),
        ("sprawdź", False),
        ("skaluj", False),
        ("wariant", True),
        ("za wcześnie", False),
    ]


def test_report_leads_with_what_to_do_then_one_table(tmp_path):
    ads = [result(name="H11 maluszek w 3D", decision="insufficient_data", cpi=None, first_party_installs=0, spend=6.57)]
    runs = write_runs(
        tmp_path,
        {
            "2026-10-30": {
                "Apple Ads PL": channel(),
                "Apple z wyświetleniami": {
                    **channel("Apple z wyświetleniami", reconciliation=1.43),
                    "variant_of": "Apple Ads PL",
                },
                "Meta PL": channel("Meta PL", ads=ads, decision="insufficient_data", cpi=None, first_party_installs=0),
            }
        },
    )
    html = render_view(runs)
    todo = html[html.index("Co zrobić") : html.index("Wyniki")]
    table = html[html.index("Wyniki") : html.index("<details")]

    assert "Apple Ads PL" in todo and "0,82 € za instalację, limit 1,00 €" in todo
    assert "Apple z wyświetleniami" not in todo and "Apple z wyświetleniami" not in table
    assert "H11 maluszek w 3D" in table
    assert "Apple z wyświetleniami" in html[html.index("Warianty pomiaru") :]
    assert "dane do 29.10" in html


def test_days_are_listed_under_details(tmp_path):
    days = [result(name="2026-10-25", decision="iterate", cpi=1.3425, first_party_installs=12)]
    html = render_view(write_runs(tmp_path, {"2026-10-30": {"Apple Ads PL": channel(days=days)}}))
    details = html[html.index("Dzień po dniu") :]
    assert "25.10" in details and "1,34 €" in details


def test_names_are_escaped(tmp_path):
    hostile = "<script>alert(1)</script>"
    html = render_view(write_runs(tmp_path, {"2026-10-30": {hostile: channel(hostile)}}))
    assert "<script>alert" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_every_run_is_in_the_file_and_the_newest_shows_first(tmp_path):
    runs = write_runs(tmp_path, {"2026-10-29": {"A": channel("A")}, "2026-10-30": {"A": channel("A")}})
    html = render_view(runs)
    sections = re.findall(r'<section class="run" data-run="(\d)"( hidden)?>', html)
    assert sections == [("0", ""), ("1", " hidden")]
    assert html.index('value="0">2026-10-30') < html.index('value="1">2026-10-29')


def test_view_is_one_self_contained_file(tmp_path):
    write_runs(tmp_path, {"2026-10-30": {"A": channel("A")}})
    html = write_view(tmp_path, tmp_path / "view.html").read_text()
    assert html.startswith("<!doctype html>") and 'lang="pl"' in html
    assert not re.search(r"""(src|href)\s*=\s*["']?https?:""", html)
    assert "<link" not in html and "@import" not in html and "fetch(" not in html


def test_view_without_runs_says_how_to_make_one(tmp_path):
    html = write_view(tmp_path, tmp_path / "view.html").read_text()
    assert "Brak raportów" in html and "fpmeasure run" in html


def test_cli_view_writes_the_html_file(tmp_path, capsys):
    (tmp_path / "reports" / "2026-10-30").mkdir(parents=True)
    (tmp_path / "reports" / "2026-10-30" / "results.json").write_text(json.dumps({"A": channel("A")}))
    out = tmp_path / "view.html"

    main(["view", "--reports", str(tmp_path / "reports"), "--out", str(out)])

    assert "Co zrobić" in out.read_text()
    assert str(out) in capsys.readouterr().out


def test_small_counts_are_not_compared_with_the_platform():
    day = entry(result(decision="iterate", cpi=1.34, first_party_installs=12, platform_installs=20, reconciliation=0.6), **CH)
    assert (day["on_hold"], day["verdict"]) == (False, "popraw kreacje")
    assert day["match_text"] == "za mało instalacji, żeby porównać"


def test_text_columns_align_their_headers_with_their_text(tmp_path):
    html = render_view(write_runs(tmp_path, {"2026-10-30": {"A": channel("A")}}))
    assert '<th scope="col" class="text">Wynik</th>' in html
    assert '<th scope="col" class="text">Porównanie</th>' in html
