"""Markdown report: one table per channel, then per ad when ads are mapped."""


def _money(value) -> str:
    return "—" if value is None else f"{value:.2f}"


def _count(value) -> str:
    return "<k" if value is None else str(value)


def _available(value) -> str:
    return "n/a" if value is None else str(value)


def _pct(value) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _ratio(value) -> str:
    return "—" if value is None else f"{value:.2f}"


def _rate_ci(r: dict) -> str:
    if r["paying_rate"] is None:
        return "—"
    low, high = r.get("paying_rate_low"), r.get("paying_rate_high")
    ci = f" ({_pct(low)}–{_pct(high)})" if low is not None else ""
    return _pct(r["paying_rate"]) + ci


HEADER = (
    "| name | spend | clicks | platform installs | first-party installs"
    " | first-party CPI | platform CPI | first-party / platform | paying"
    " | paying rate (95% CI) | vs organic | decision |\n"
    "|---|---|---|---|---|---|---|---|---|---|---|---|\n"
)


def _row(r: dict) -> str:
    paying = _count(r["paying"]) + ("*" if r["paying_incomplete"] else "")
    return (
        f"| {r['name']} | {_money(r['spend'])} | {r['clicks']}"
        f" | {_available(r['platform_installs'])} | {_count(r['first_party_installs'])}"
        f" | {_money(r['cpi'])} | {_money(r['platform_cpi'])}"
        f" | {_ratio(r['reconciliation'])} | {paying} | {_rate_ci(r)}"
        f" | {_ratio(r['quality_ratio'])} | {r['decision']} |\n"
    )


def render(results: dict, *, min_cell: int) -> str:
    out = ["# First-party paid acquisition report\n\n"]
    for name, result in results.items():
        channel = result["channel"]
        out.append(
            f"## {name}\n\n{channel['since']} – {channel['until']}, {result.get('currency') or 'account currency'}."
            f" Ceiling {result['ceiling']:.2f}, stop above {result['stop_above']:.2f}"
            " (per first-party install).\n\n"
            + (f"{result['note']}\n\n" if result.get("note") else "")
        )
        out.append(HEADER + _row(channel))
        if result["ads"]:
            out.append("\nPer ad:\n\n" + HEADER + "".join(_row(a) for a in result["ads"]))
        if result.get("days"):
            out.append("\nPer day:\n\n" + HEADER + "".join(_row(d) for d in result["days"]))
        out.append("\n")
    out.append(
        f"`<k`: fewer than {min_cell}, suppressed. `*`: some cohorts are still inside"
        " their conversion window, so paying counts will rise. `vs organic`: paying"
        " rate relative to unattributed (organic) new customers in the same window.\n"
    )
    return "".join(out)
