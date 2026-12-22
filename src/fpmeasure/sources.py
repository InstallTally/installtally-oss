"""Explicit, workspace/product-bound data sources. Secrets and local paths never go to tools."""

import json
import sqlite3
from datetime import date
from pathlib import Path
from fpmeasure.service import ServiceError


class DataSources:
    def __init__(self, service, registry=None):
        self.service = service
        self.registry = registry or {}

    def list_sources(self, workspace, product_id):
        self.service.get_product(workspace, product_id)
        return [
            {"id": key, "type": cfg["type"], "supports_sync": True}
            for key, cfg in self.registry.items()
            if cfg.get("workspace") == workspace and cfg.get("product_id") == product_id
        ]

    def sync(self, workspace, product_id, source_id, since, until):
        p = self.service.get_product(workspace, product_id)
        cfg = self.registry.get(source_id, {})
        if cfg.get("workspace") != workspace or cfg.get("product_id") != product_id:
            raise ServiceError("Data source not found or access denied")
        try:
            start = date.fromisoformat(since)
            end = date.fromisoformat(until)
            if start > end or (end - start).days > 366:
                raise ValueError()
        except ValueError:
            raise ServiceError(
                "Provide an inclusive date range of at most 367 days"
            ) from None
        if cfg["type"] != "apple_ads_sqlite":
            raise ServiceError(
                "Unsupported source; use product-scoped aggregate imports"
            )
        app_id = cfg["ios_app_id"]
        if p["config"]["ios_app_id"] != app_id:
            raise ServiceError("Source app ID differs from registered product")
        path = Path(cfg["db"]).expanduser().resolve()
        # Registry paths come only from the operator's private config, never tool arguments.
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            campaigns = {}
            for r in db.execute("SELECT payload FROM entities WHERE kind='campaign'"):
                payload = json.loads(r["payload"])
                if str(payload.get("promotedObjectId")) == app_id:
                    campaigns[int(payload["id"])] = payload
            rows = [
                r
                for r in db.execute(
                    "SELECT * FROM daily_metrics WHERE level='campaign' AND granularity='DAILY' AND date BETWEEN ? AND ?",
                    (since, until),
                )
                if r["campaign_id"] in campaigns
            ]
            filtered = []
            for r in rows:
                if not r["currency"]:
                    if r["spend"] or r["taps"] or r["tap_new_downloads"]:
                        raise ServiceError(
                            "Provider row with activity has no currency; sync aborted"
                        )
                    continue
                filtered.append(r)
            rows = filtered
            spend = []
            outcomes = []
            for r in rows:
                camp = campaigns[r["campaign_id"]]
                countries = (
                    camp.get("targeting", {})
                    .get("countryOrRegion", {})
                    .get("include", [])
                )
                country = countries[0] if len(countries) == 1 else ""
                base = {
                    "day": r["date"],
                    "channel": "apple_ads",
                    "campaign": str(r["campaign_id"]),
                    "country": country,
                }
                spend.append(
                    base
                    | {
                        "ad": "",
                        "currency": r["currency"],
                        "spend": r["spend"],
                        "clicks": r["taps"],
                    }
                )
                outcomes.append(
                    base | {"platform": "ios", "installs": r["tap_new_downloads"]}
                )
            source = "apple_ads:" + source_id
            if spend:
                self.service.import_spend(workspace, product_id, spend, source)
                self.service.import_outcomes(workspace, product_id, outcomes, source)
            return {
                "source": source,
                "rows": len(rows),
                "data_through": max((r["date"] for r in rows), default=None),
                "last_provider_ingest": max(
                    (r["ingested_at"] for r in rows), default=None
                ),
                "method": "Apple tap-through new downloads; excludes redownloads and view-through installs",
                "limitation": "Reads the existing local provider snapshot; does not claim to refresh Apple itself.",
            }
        finally:
            db.close()
