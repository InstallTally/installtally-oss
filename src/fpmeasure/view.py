"""`fpmeasure view`: one self-contained HTML report over every reports/<run>/results.json.

A plain report in Polish: "Co zrobić" (one sentence per channel), one results
table, details collapsed below. The page is rendered here, so every rule it
shows is tested in Python; a few lines of script only switch between runs.
"""

import json
from html import escape
from importlib.resources import files
from pathlib import Path

NBSP = " "

# First-party ÷ platform installs outside this band means the two disagree on
# what an install is (window, reinstalls, view-through), so the cost per install
# is not trusted until someone finds out why.
HEALTH_BAND = (0.7, 1.3)
# Below this many platform installs (a single day, a small ad) the two sources
# differ by time zone and reporting lag alone, so they are not compared.
MIN_TO_COMPARE = 30

VERDICTS = {
    "scale": ("skaluj", "▲"),
    "iterate": ("popraw kreacje", "◆"),
    "stop": ("wyłącz", "■"),
    "insufficient_data": ("za wcześnie", "○"),
}
ON_HOLD = ("sprawdź pomiar", "!")

# The report leads with what needs action: stop, iterate, on hold, scale, too early.
URGENCY = {"stop": 0, "iterate": 1, "on_hold": 2, "scale": 3, "insufficient_data": 4}

CURRENCY_SYMBOLS = {"EUR": "€", "PLN": "zł", "USD": "$", "GBP": "£"}


def _number(value: float, decimals: int) -> str:
    text = f"{value:,.{decimals}f}"
    return text.replace(",", NBSP).replace(".", ",")


def _money(value, currency: str, decimals: int = 2) -> str:
    if value is None:
        return "—"
    symbol = CURRENCY_SYMBOLS.get(currency, currency)
    return f"{_number(value, decimals)}{NBSP}{symbol}" if symbol else _number(value, decimals)


def _pct(value) -> str:
    return "—" if value is None else f"{_number(value * 100, 1)}%"


def _count(value, min_cell) -> str:
    if value is not None:
        return str(value)
    return f"<{min_cell}" if min_cell else "<k"


def _day(iso: str) -> str:
    _, month, day = iso.split("-")
    return f"{day}.{month}"


def _health(r: dict) -> str:
    ratio = r.get("reconciliation")
    if r.get("platform_installs") is None:
        return "no_platform"
    if ratio is None or r["platform_installs"] < MIN_TO_COMPARE:
        return "too_few"
    low, high = HEALTH_BAND
    return "ok" if low <= ratio <= high else "check"


def _advice(r: dict, on_hold: bool, currency: str, ceiling: float, stop_above: float) -> str:
    cost = _money(r["cpi"], currency)
    if on_hold:
        return f"nasze instalacje to {_number(r['reconciliation'], 2)}× liczby z platformy, najpierw wyjaśnij różnicę"
    if r["decision"] == "scale":
        return f"{cost} za instalację, limit {_money(ceiling, currency)}"
    if r["decision"] == "iterate":
        return f"{cost} za instalację, powyżej limitu {_money(ceiling, currency)}"
    if r["decision"] == "stop":
        return f"{cost} za instalację, powyżej progu wyłączenia {_money(stop_above, currency)}"
    if r["first_party_installs"] == 0:
        return "brak przypisanych instalacji"
    return "za mało instalacji, żeby ocenić"


def _match(r: dict, state: str) -> str:
    if state == "no_platform":
        return "platforma nie podaje liczby instalacji"
    if state == "too_few":
        return "za mało instalacji, żeby porównać"
    share = f"nasze: {r['first_party_installs']}, platformy: {r['platform_installs']} ({r['reconciliation'] * 100:.0f}%)"
    return f"{share}, w normie" if state == "ok" else f"{share}, za duża różnica: sprawdź pomiar"


def _paying_vs(r: dict) -> str:
    rate, low, high = r.get("paying_rate"), r.get("paying_rate_low"), r.get("paying_rate_high")
    baseline = r.get("baseline_paying_rate")
    if rate is None or baseline is None or low is None:
        return "—"
    if low <= baseline <= high:
        return "bez wyraźnej różnicy"
    return "wyraźnie więcej niż bez przypisania" if rate > baseline else "wyraźnie mniej niż bez przypisania"


def entry(r: dict, *, currency: str, ceiling: float, stop_above: float, min_cell: int | None = None) -> dict:
    state = _health(r)
    on_hold = state == "check"
    verdict, glyph = ON_HOLD if on_hold else VERDICTS.get(r["decision"], VERDICTS["insufficient_data"])
    low, high = r.get("paying_rate_low"), r.get("paying_rate_high")
    return {
        "name": r["name"],
        "since": r.get("since"),
        "until": r.get("until"),
        "decision": r["decision"],
        "on_hold": on_hold,
        "chip": "on_hold" if on_hold else r["decision"],
        "verdict": verdict,
        "glyph": glyph,
        "advice": _advice(r, on_hold, currency, ceiling, stop_above),
        "spend": r["spend"],
        "spend_text": _money(r["spend"], currency, 0),
        "installs_text": _count(r["first_party_installs"], min_cell),
        "cpi_text": _money(r["cpi"], currency),
        "match_text": _match(r, state),
        "paying_text": _count(r["paying"], min_cell),
        "paying_incomplete": bool(r.get("paying_incomplete")),
        "paying_rate_text": "—" if r.get("paying_rate") is None else f"{_pct(r['paying_rate'])} ({_pct(low)}–{_pct(high)})",
        "baseline_rate_text": _pct(r.get("baseline_paying_rate")),
        "paying_vs_text": _paying_vs(r),
    }


def _channel(name: str, result: dict) -> dict:
    money = {"currency": result.get("currency", ""), "ceiling": result["ceiling"], "stop_above": result["stop_above"]}
    k = result.get("min_cell")
    return {
        "name": name,
        **money,
        "ceiling_text": _money(result["ceiling"], money["currency"]),
        "note": result.get("note", ""),
        "min_cell": k,
        "min_installs": result.get("min_installs"),
        "variant_of": result.get("variant_of"),
        "summary": entry(result["channel"], **money, min_cell=k),
        "ads": [entry(a, **money, min_cell=k) for a in result.get("ads", [])],
        "days": [entry(d, **money, min_cell=k) for d in result.get("days", [])],
    }


def _urgency(channel: dict) -> tuple:
    return (URGENCY.get(channel["summary"]["chip"], URGENCY["insufficient_data"]), -channel["summary"]["spend"])


def _ordered(channels: list[dict]) -> list[dict]:
    """Primaries by urgency, each followed by its variants (same spend, counted another way)."""
    names = {c["name"] for c in channels}
    primaries = [c for c in channels if c["variant_of"] not in names]
    ordered = []
    for primary in sorted(primaries, key=_urgency):
        ordered.append({**primary, "variant": False})
        ordered += [{**c, "variant": True} for c in channels if c["variant_of"] == primary["name"]]
    return ordered


def load_runs(reports_dir: str | Path) -> list[dict]:
    runs = []
    for path in sorted(Path(reports_dir).glob("*/results.json"), reverse=True):
        results = json.loads(path.read_text())
        runs.append({"run": path.parent.name, "channels": _ordered([_channel(n, r) for n, r in results.items()])})
    return runs


# --- HTML -------------------------------------------------------------------

e = escape


def _chip(x: dict) -> str:
    return f'<span class="chip {x["chip"]}"><span aria-hidden="true">{x["glyph"]}</span> {e(x["verdict"])}</span>'


def _table(head: list[str], rows: list[str], label: str, text_cols: tuple[int, ...] = ()) -> str:
    text = ' class="text"'
    cells = "".join(f'<th scope="col"{text if i in text_cols else ""}>{e(h)}</th>' for i, h in enumerate(head))
    return (
        f'<div class="scroll" role="region" aria-label="{e(label)}" tabindex="0"><table>'
        f"<thead><tr>{cells}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _result_row(x: dict, limit: str, *, kind: str) -> str:
    return (
        f'<tr class="{kind}"><th scope="row">{e(x["name"])}</th><td>{x["spend_text"]}</td>'
        f'<td>{e(x["installs_text"])}</td><td>{x["cpi_text"]}</td><td>{limit}</td><td>{_chip(x)}</td></tr>'
    )


def _section(index: int, body: str) -> str:
    return f'<section class="run" data-run="{index}"{" hidden" if index else ""}>{body}</section>'


def _run(run: dict, index: int) -> str:
    channels = run["channels"]
    if not channels:
        return _section(
            index,
            '<p class="empty">Ten raport nie ma kanałów. Dodaj sekcję <code>[[channels]]</code> do konfiguracji'
            " i uruchom <code>fpmeasure run</code> ponownie.</p>",
        )
    primaries = [c for c in channels if not c["variant"]]
    variants = [c for c in channels if c["variant"]]
    until = max((c["summary"]["until"] for c in channels if c["summary"]["until"]), default=None)
    k = next((c["min_cell"] for c in channels if c["min_cell"]), None)
    min_installs = next((c["min_installs"] for c in channels if c["min_installs"]), None)

    todo = "".join(
        f'<li>{_chip(c["summary"])} <strong>{e(c["name"])}</strong>: {e(c["summary"]["advice"])}</li>' for c in primaries
    )
    rows = []
    for c in primaries:
        rows.append(_result_row({**c["summary"], "name": c["name"]}, c["ceiling_text"], kind="channel"))
        rows += [_result_row(a, "", kind="ad") for a in c["ads"]]
    results = _table(["Kanał / reklama", "Wydano", "Instalacje", "Koszt instalacji", "Limit", "Decyzja"], rows, "Wyniki")

    days = "".join(
        f"<h3>{e(c['name'])}</h3>"
        + _table(
            ["Dzień", "Wydano", "Instalacje", "Koszt instalacji", "Decyzja"],
            [
                f'<tr><th scope="row">{_day(d["name"])}</th><td>{d["spend_text"]}</td><td>{e(d["installs_text"])}</td>'
                f"<td>{d['cpi_text']}</td><td>{_chip(d)}</td></tr>"
                for d in c["days"]
            ],
            f"Dzień po dniu: {c['name']}",
        )
        for c in channels
        if c["days"]
    ) or "<p>Brak podziału na dni. Ustaw <code>daily = true</code> przy kanale w konfiguracji.</p>"

    variant_block = ""
    if variants:
        variant_rows = [
            f'<tr><th scope="row">{e(v["name"])}</th><td>{e(v["summary"]["installs_text"])}</td>'
            f'<td>{v["summary"]["cpi_text"]}</td><td>{_chip(v["summary"])}</td>'
            f'<td class="text">{e(v["summary"]["advice"])}</td></tr>'
            for v in variants
        ]
        variant_block = (
            "<details><summary>Warianty pomiaru</summary>"
            "<p>Ta sama kampania i te same wydatki, ale instalacje liczone inaczej. Służą do sprawdzenia pomiaru, nie do decyzji.</p>"
            + _table(
                ["Wariant", "Instalacje", "Koszt instalacji", "Ocena", "Dlaczego"], variant_rows, "Warianty pomiaru", (4,)
            )
            + "</details>"
        )

    paying_rows = [
        f'<tr><th scope="row">{e(c["name"])}</th>'
        f'<td>{e(c["summary"]["paying_text"])}{"*" if c["summary"]["paying_incomplete"] else ""}</td>'
        f'<td>{c["summary"]["paying_rate_text"]}</td><td>{c["summary"]["baseline_rate_text"]}</td>'
        f'<td class="text">{e(c["summary"]["paying_vs_text"])}</td></tr>'
        for c in channels
    ]
    match_rows = [
        f'<tr><th scope="row">{e(c["name"])}</th><td class="text">{e(c["summary"]["match_text"])}</td></tr>'
        for c in channels
    ]
    notes = "".join(f"<dt>{e(c['name'])}</dt><dd>{e(c['note'])}</dd>" for c in channels if c["note"])
    hidden_counts = (
        f" &lt;{k} oznacza mniej niż {k} osób: ukrywamy takie liczby, żeby nikogo nie dało się wskazać." if k else ""
    )
    stop_rule = f" i jest co najmniej {min_installs} instalacji" if min_installs else " i jest dość instalacji"

    return _section(
        index,
        f"""
<p class="as-of">{f"dane do {_day(until)}" if until else ""}</p>
<h2>Co zrobić</h2>
<ul class="todo">{todo}</ul>
<h2>Wyniki</h2>
{results}
<p class="note">Instalacje to osoby, którym nasze dane (RevenueCat) przypisały kanał lub reklamę. Koszt instalacji = wydatki ÷ instalacje.{hidden_counts}</p>
<details><summary>Dzień po dniu</summary>{days}</details>
{variant_block}
<details><summary>Ilu zaczyna płacić</summary>
<p>Odsetek osób z reklamy, które zaczęły płacić, w porównaniu z instalacjami bez przypisania w tym samym czasie. W nawiasie przedział niepewności (95%). Gwiazdka: ostatnie instalacje mogą jeszcze zacząć płacić.</p>
{_table(["Kanał", "Płacący", "Odsetek płacących", "Bez przypisania", "Porównanie"], paying_rows, "Ilu zaczyna płacić", (4,))}
</details>
<details><summary>Zgodność z platformami</summary>
<p>Porównanie naszych instalacji z liczbą, którą podaje platforma reklamowa. Różnica do 30% w każdą stronę jest w normie. Większa oznacza, że oba źródła liczą instalację inaczej i najpierw trzeba to wyjaśnić.</p>
{_table(["Kanał", "Wynik"], match_rows, "Zgodność z platformami", (1,))}
</details>
<details><summary>Jak to liczymy</summary>
<ul class="rules">
<li><strong>Skaluj</strong>: koszt instalacji mieści się w limicie, czyli w kwocie, która się opłaca (z konfiguracji kanału).</li>
<li><strong>Popraw kreacje</strong>: koszt jest powyżej limitu.</li>
<li><strong>Wyłącz</strong>: koszt jest powyżej progu wyłączenia{stop_rule}.</li>
<li><strong>Za wcześnie</strong>: brak instalacji albo za mało, żeby ocenić.</li>
<li><strong>Sprawdź pomiar</strong>: nasze instalacje różnią się od liczby platformy o więcej niż 30%.</li>
</ul>
{f'<dl class="notes">{notes}</dl>' if notes else ""}
</details>
""",
    )


def render_view(runs: list[dict]) -> str:
    template = files("fpmeasure").joinpath("view.html").read_text(encoding="utf-8")
    if runs:
        body = "".join(_run(run, i) for i, run in enumerate(runs))
    else:
        body = (
            '<p class="empty">Brak raportów. Uruchom <code>fpmeasure run --config &lt;plik&gt; --out reports/&lt;data&gt;</code>,'
            " a potem <code>fpmeasure view</code>.</p>"
        )
    options = "".join(f'<option value="{i}">{e(run["run"])}</option>' for i, run in enumerate(runs))
    picker = f'<label class="picker">Raport z dnia <select id="run">{options}</select></label>' if len(runs) > 1 else ""
    return template.replace("<!--PICKER-->", picker).replace("<!--RUNS-->", body)


def write_view(reports_dir: str | Path, out: str | Path) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_view(load_runs(reports_dir)), encoding="utf-8")
    return out
