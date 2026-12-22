"""`fpmeasure run --config config.toml`: load sources, join, decide, report."""

import argparse
import json
import os
import tomllib
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

from fpmeasure.connectors import apple_ads, meta, revenuecat
from fpmeasure.metrics import evaluate_channel
from fpmeasure.model import OutcomeRow, SpendRow
from fpmeasure.report import render
from fpmeasure.view import write_view


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def load_spend(cfg: dict) -> list[SpendRow]:
    source = cfg["source"]
    if source == "apple_ads_sqlite":
        return apple_ads.load_campaign_days(
            os.path.expanduser(cfg["db"]),
            since=_date(cfg["since"]),
            until=_date(cfg["until"]),
            label_prefix=cfg.get("label_prefix"),
            include_redownloads=cfg.get("include_redownloads", False),
        )
    if source == "meta_insights_file":
        return meta.parse_insights(json.loads(Path(cfg["file"]).read_text()))
    if source == "meta_graph_api":
        return meta.fetch_ad_insights(
            access_token=Path(os.path.expanduser(cfg["token_file"])).read_text().strip(),
            ad_account_id=cfg["ad_account_id"],
            campaign_id=cfg["campaign_id"],
            since=_date(cfg["since"]),
            until=_date(cfg["until"]),
        )
    raise ValueError(f"unknown spend source {source!r}")


def load_outcomes(cfg: dict, channel: str) -> list[OutcomeRow]:
    source = cfg["source"]
    if source == "revenuecat_chart_file":
        return revenuecat.load_chart_file(cfg["file"], channel=channel)
    if source == "revenuecat_api":
        return revenuecat.fetch_chart(
            api_key=os.environ[cfg.get("api_key_env", "REVENUECAT_API_KEY")],
            project_id=cfg["project_id"],
            chart=cfg.get("chart", "conversion_to_paying"),
            start=_date(cfg["since"]),
            end=_date(cfg["until"]),
            segment=cfg["segment"],
            filters=cfg.get("filters", []),
            channel=channel,
        )
    raise ValueError(f"unknown outcome source {source!r}")


def _evaluate(name, spend_rows, outcome_rows, segments, channel_cfg, run_cfg):
    return evaluate_channel(
        name=name,
        spend_rows=spend_rows,
        outcome_rows=outcome_rows,
        attributed_segments=segments,
        baseline_segment=channel_cfg["outcomes"].get("baseline_segment"),
        ceiling=channel_cfg["ceiling"],
        stop_above=channel_cfg["stop_above"],
        min_cell=run_cfg.get("min_cell", 5),
        min_installs=run_cfg.get("min_installs", 100),
        attribution_since=_date(channel_cfg.get("attribution_since")),
    )


def run_config(config_path: str | Path, *, out_dir: str | Path) -> tuple[dict, str]:
    config = tomllib.loads(Path(config_path).read_text())
    run_cfg = config.get("run", {})
    results: dict = {}

    for channel_cfg in config["channels"]:
        name = channel_cfg["name"]
        spend_rows = load_spend(channel_cfg["spend"])
        outcome_rows = load_outcomes(channel_cfg["outcomes"], channel=name)
        segments = channel_cfg["outcomes"]["attributed_segments"]
        channel = _evaluate(name, spend_rows, outcome_rows, segments, channel_cfg, run_cfg)

        ads = []
        for ad_name, segment in channel_cfg.get("ads", {}).items():
            ad_spend = [r for r in spend_rows if r.ad == ad_name]
            ads.append(
                replace(
                    _evaluate(ad_name, ad_spend, outcome_rows, [segment], channel_cfg, run_cfg),
                    name=ad_name,
                )
            )

        days = []
        if channel_cfg.get("daily"):
            since = _date(channel_cfg.get("attribution_since"))
            for day in sorted({r.day for r in spend_rows} | {r.day for r in outcome_rows}):
                if since and day < since:
                    continue
                days.append(
                    replace(
                        _evaluate(
                            day.isoformat(),
                            [r for r in spend_rows if r.day == day],
                            [r for r in outcome_rows if r.day == day],
                            segments,
                            channel_cfg,
                            run_cfg,
                        ),
                        name=day.isoformat(),
                    )
                )

        results[name] = {
            "channel": asdict(channel),
            "ads": [asdict(a) for a in ads],
            "days": [asdict(d) for d in days],
            "ceiling": channel_cfg["ceiling"],
            "stop_above": channel_cfg["stop_above"],
            "currency": channel_cfg.get("currency", ""),
            "note": channel_cfg.get("note", ""),
            "min_cell": run_cfg.get("min_cell", 5),
            "min_installs": run_cfg.get("min_installs", 100),
            "variant_of": channel_cfg.get("variant_of"),
        }

    results = json.loads(json.dumps(results, default=str))
    markdown = render(results, min_cell=run_cfg.get("min_cell", 5))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2))
    (out / "report.md").write_text(markdown)
    return results, markdown


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fpmeasure")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="measure every channel in a config")
    run.add_argument("--config", required=True)
    run.add_argument("--out", default="reports/latest")
    view = sub.add_parser("view", help="write one HTML page over every run in a reports folder")
    view.add_argument("--reports", default="reports")
    view.add_argument("--out", default="reports/view.html")
    args = parser.parse_args(argv)
    if args.command == "view":
        print(write_view(args.reports, args.out))
        return
    _, markdown = run_config(args.config, out_dir=args.out)
    print(markdown)
