"""Public documentation contracts, generated without production credentials."""

import argparse
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fpmeasure.mcp_server import build_mcp
from fpmeasure.server import ProductInput, LinkInput, InstallInput, AppleProviderTokenInput
from fpmeasure.service import Service
from fpmeasure.report_sources import SourceEnabledInput, StoreSyncInput
from fpmeasure.apple_contracts import apple_models, add_apple_paths


def _json_response(description, schema=None):
    return {
        "description": description,
        "content": {"application/json": {"schema": schema or {"type": "object"}}},
    }


def _ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def _object(properties):
    return {"type": "object", "properties": properties, "required": list(properties)}


def _response_models(product_input):
    text = {"type": "string"}
    flag = {"type": "integer", "enum": [0, 1]}
    count = {"type": ["integer", "null"], "minimum": 0}
    def strings(names):
        return {name: text for name in names.split()}
    def array(item):
        return {"type": "array", "items": item}
    missing = _object({
        "reason": {"enum": ["report_not_there_yet", "report_before_spend", "not_named", "no_report_days",
                            "no_campaign_report", "outside_date_range"]},
        "link_created": {"type": "string", "format": "date"},
        "first_spend": {"type": ["string", "null"], "format": "date"},
        "report_days": {"type": "integer", "minimum": 0},
    }) | {"description": (
        "Only with status not_in_report: why the store report has no row for this link. "
        "report_not_there_yet: the report ends before the link was created or before the selected dates, "
        "or report_through is null because nothing was imported yet from the connected detailed report. "
        "report_before_spend: the report ends before first_spend, the first imported spend for this link "
        "and platform, so it may not cover the ads yet. "
        "not_named: the report has report_days selected days since the link was created but does not list it, "
        "because the store hides small campaigns or there were no installs. "
        "no_report_days: no report data fits the selected dates. "
        "no_campaign_report: only a standard App Store report is connected, and it never lists campaigns. "
        "outside_date_range: the selected dates end before the link was created. "
        "The install count stays unknown in every case."
    )}
    outcome = _import_schema("outcomes")["properties"]["rows"]["items"]["properties"]
    spend = _import_schema("spend")["properties"]["rows"]["items"]["properties"]
    return {
        "Product": _object(strings("id workspace slug name created_at") | {"archived": flag, "config": _object({k: v for k, v in product_input["properties"].items() if k not in ("slug", "name")})}),
        "Link": _object(strings("id product_id slug name channel country ad campaign_token created_at url") | {"test_mode": flag, "archived": flag}),
        "Report": _object(strings("product_id product_name generated_at date_basis measurement_mode revenue_status measurement_status") | {
            "since": {"type": ["string", "null"]}, "until": {"type": ["string", "null"]}, "test_mode": {"type": "boolean"},
            "totals": _object({"clicks": count, "installs": count}),
            "ios_postbacks": array(_object({
                **strings("received_day network source_identifier"),
                "framework": {"enum": ["AdAttributionKit", "SKAdNetwork"]},
                "conversion_type": {"enum": ["download", "redownload", "re-engagement"]},
                "window_index": {"enum": [0, 1, 2]},
                "postbacks": {"type": "integer", "minimum": 5},
                "unsigned_values": array(_object({"value": text, "postbacks": {"type": "integer", "minimum": 5}})),
            })) | {"description": "Delayed winning Apple postbacks by product-local receipt date. Groups below five are hidden. Never add to store counts or infer campaign revenue. Conversion values are unsigned."},
            "links": array(_object(strings("id name channel country ad campaign_token") | {"archived": flag, "clicks": count, "installs": count})),
            "link_results": array(_object(strings("link_id name channel country ad campaign_token") | {
                "archived": flag,
                "google_play": {"type": "object", "required": ["status", "acquisitions", "visitors", "report_through"], "properties": {
                    "status": {"enum": ["reported", "not_in_report", "no_report"]},
                    "acquisitions": count, "visitors": count,
                    "first_day": {"type": "string"}, "last_day": {"type": "string"},
                    "report_through": {"type": ["string", "null"]}, "missing": missing}},
                "app_store": {"type": "object", "required": ["status", "downloads", "report_through", "store_views"], "properties": {
                    "store_views": _object({
                        "page_views": count, "impressions": count, "first_period": {"type": "string", "format": "date"},
                        "report_through": {"type": "string", "format": "date"}, "lower_bound": {"const": True},
                    }) | {"type": ["object", "null"], "description": (
                        "App Store page views and impressions that Apple ties to this link's campaign token. They are minimums, "
                        "because Apple leaves small groups out, and they are never downloads or installs. Null means that Apple "
                        "does not name the campaign in the selected dates, not that nobody saw the page.")},
                    "status": {"enum": ["reported", "not_in_report", "no_report"]},
                    "downloads": {"type": ["object", "null"], "additionalProperties": {"type": "integer", "minimum": 0}},
                    "first_period": {"type": "string"}, "last_period": {"type": "string"},
                    "report_through": {"type": ["string", "null"]},
                    "suppressed_rows": {"type": "integer", "minimum": 1}, "lower_bound": {"type": "boolean"},
                    "missing": missing,
                    "granularities": {"type": "array", "items": {"enum": ["MONTHLY", "WEEKLY", "DAILY"]}, "description": "Report periods the counts come from. Each day is counted once, from the longest reported period that fits the date range."}}},
                "economics": {"type": ["object", "null"], "description": "Null in test mode. A ratio is null unless spend, store installs and campaign revenue are matched to this link, share one currency and cover the same days.", "required": ["unassigned_spend", "android", "ios"], "properties": {
                    "unassigned_spend": array(_object({"currency": {"type": "string"}, "spend": {"type": "number"}})),
                    "android": _economics("Google Play acquisitions"), "ios": _economics("App Store first-time downloads")}},
            })),
            "store_results": _object({
                "google_play": {"type": ["object", "null"], "properties": {
                    "metric": {"const": "store_listing_acquisitions"}, "source_id": text,
                    "first_day": text, "report_through": text, "incomplete_days": {"type": "integer", "minimum": 0},
                    "totals": _object({"acquisitions": {"type": "integer", "minimum": 0}, "visitors": {"type": "integer", "minimum": 0}}),
                    "days": array(_object({"day": text, "acquisitions": count, "visitors": count, "incomplete": {"type": "boolean"}})),
                    "top_sources": array(_object({"traffic_source": {"type": ["string", "null"]}, "utm_source": {"type": ["string", "null"]},
                                                  "utm_campaign": {"type": ["string", "null"]}, "acquisitions": {"type": "integer", "minimum": 0}})),
                    "sales": {"type": ["object", "null"], "description":
                        "All Google Play sales on the selected days, from new and older customers: prices without tax, before Google's fee, "
                        "with refunds subtracted, converted to USD. Google does not say when a buyer installed the app, so never divide this "
                        "by ad spend or call it a return. Null unless the owner turned on sales, and for days Google may still add to.", "properties": {
                            "sales_usd": {"type": "number"}, "orders": {"type": "integer", "minimum": 0}, "refunds": {"type": "integer", "minimum": 0},
                            "first_day": text, "report_through": text,
                            "incomplete": {"type": "boolean", "description": "Some orders are left out of sales_usd: their currency has no "
                                           "published rate or their status is unknown."},
                            "currencies_without_rate": array(text),
                            "unknown_orders": {"type": "integer", "minimum": 0}}},
                }},
                "app_store": {"type": ["object", "null"], "properties": {
                    "metric": {"const": "app_store_downloads"}, "source_id": {"type": ["string", "null"], "description":
                        "The connected App Store source. Its own rows can be lower than these totals; see `report` of each day."},
                    "first_period": text, "report_through": text,
                    "totals": _object({"first_time_download": {"type": "integer", "minimum": 0}, "redownload": {"type": "integer", "minimum": 0}}),
                    "excluded": _object({k: {"type": "integer", "minimum": 0} for k in ("auto_update", "manual_update", "restore")}),
                    "hidden_rows": _object({k: {"type": "integer", "minimum": 0} for k in ("first_time_download", "redownload")}),
                    "days": array(_object({"day": text, "report": {"enum": ["standard", "detailed"], "description":
                                               "Apple's report behind this day. Standard covers the whole app; detailed leaves small groups out."},
                                           "first_time_download": {"type": "integer", "minimum": 0},
                                           "redownload": {"type": "integer", "minimum": 0}, "lower_bound": {"type": "boolean", "description":
                                               "True when the counts are a minimum: only a detailed report covers the day, or Apple hid a count."},
                                           "complete": {"type": "boolean", "description":
                                               "False while Apple can still add downloads to the day: it completes a day two days later."}})),
                    "top_sources": array(_object({"source_type": text, "downloads": {"type": "integer", "minimum": 0}})),
                    "lower_bound": {"type": "boolean"},
                    "revenue": {"type": ["object", "null"], "description":
                        "All App Store proceeds on the selected days, from new and older customers: after Apple's commission and taxes, "
                        "estimated by Apple in USD. Null without Apple's Standard purchases report.", "properties": {
                            "proceeds_usd": {"type": "number"}, "purchases": {"type": "integer"},
                            "first_day": text, "report_through": text,
                            "incomplete": {"type": "boolean", "description": "One of Apple's reports for these days could not be read, so the total is a minimum."}}},
                }},
            }),
            "overall_economics": {"type": ["object", "null"], "description":
                "Cost per install and return on ad spend for everything the store reports, without campaign links. People who came without "
                "an ad are included, so for the ads alone the cost per install is at least this high and the return at most this high. "
                "Never a campaign result. Null in test mode.", "properties": {
                    "unassigned_spend": array(_object({"currency": text, "spend": {"type": "number"}})),
                    "android": _overall("Google Play acquisitions"), "ios": _overall("App Store first-time downloads")}},
            "costs": array(_object(strings("currency source data_through last_import") | {"spend": {"type": "number"}, "platform_clicks": {"type": "integer"}})),
            "spend_rows": array(_object(spend | strings("source imported_at"))),
            "aggregate_outcomes": array(_object(outcome | strings("source imported_at"))),
            "limitations": array(text),
        }),
    }


def _overall(installs):
    number = {"type": ["number", "null"]}
    whole = {"type": ["integer", "null"]}
    day = {"type": ["string", "null"]}
    return _object({
        "status": {"enum": ["ok", "no_platform_spend", "mixed_currencies", "overlapping_spend_sources", "not_reported_yet", "hidden_counts", "no_installs"]},
        "spend": {**number, "description": "All spend recorded for this platform on the selected days."},
        "currency": day,
        "spend_sources": {"type": "array", "items": {"type": "string"}},
        "ad_days": {**whole, "description": "Selected days with spend that the store has completely reported. Installs, revenue and averages use only these days."},
        "first_day": {**day, "description": "First of the ad_days."},
        "last_day": {**day, "description": "Last of the ad_days."},
        "matched_spend": {**number, "description": "Spend on the ad_days."},
        "installs": {**whole, "description": f"{installs} on the ad_days, with or without an ad. Null when the store hides the counts."},
        "installs_lower_bound": {"type": "boolean"},
        "cost_per_install": {**number, "description": "matched_spend divided by installs."},
        "installs_per_day": {**number, "description": "Average of the ad_days."},
        "installs_per_day_before": {**number, "description": "Average of up to 14 days before first_day without recorded spend, for comparison. Null with fewer "
                                                             "than 7 such days, with gaps in the report, or when either period has only minimum counts. Not every ad is recorded, "
                                                             "so do not credit the difference to the ads."},
        "days_before": {**whole, "description": "Days in installs_per_day_before."},
        "revenue_status": {"enum": ["ok", "no_revenue_report", "starts_later", "not_reported_yet", "incomplete_report", "exchange_rate_unknown"]},
        "revenue_from": {**day, "description": "First day Apple's purchases report covers."},
        "revenue_usd": {**number, "description": "App Store proceeds through revenue_through from people who downloaded the app on the ad_days. "
                                                 "Apple names the download day for 30 days."},
        "revenue": {**number, "description": "revenue_usd in the spend currency."},
        "exchange_rate": number, "revenue_through": day,
        "roas": {**number, "description": "revenue divided by matched_spend, as if every install came from an ad. It covers payments within 30 days "
                                          "of the download and grows while these people keep paying."},
    })


def _economics(installs):
    number = {"type": ["number", "null"]}
    day = {"type": ["string", "null"]}
    return {"type": "object", "additionalProperties": False, "required": [
        "spend", "currency", "installs", "installs_source", "installs_lower_bound", "cpi", "cpi_spend", "cpi_through", "cpi_status",
        "revenue", "revenue_source", "roas", "roas_spend", "roas_through", "roas_status",
        "revenue_usd", "exchange_rate", "trial_starts", "paid_starts", "first_opens", "first_opens_through",
        "first_opens_after_play"], "properties": {
        "spend": number, "currency": day,
        "installs": {"type": ["integer", "null"], "description": f"{installs} for this link; null when the store has not listed it (unknown, not zero)."},
        "installs_source": {"enum": ["store_report", "campaigns_file", "google_analytics", None], "description": (
            "store_report: the imported store report. campaigns_file: total downloads, with redownloads, from the campaigns file "
            "a person exported from App Store Connect. google_analytics: Android first opens from the optional Google Analytics "
            "connection, until Google Play lists the link. Null when installs are unknown.")},
        "installs_lower_bound": {"type": "boolean"},
        "cpi": {**number, "description": "cpi_spend divided by installs."},
        "cpi_spend": {**number, "description": "Spend up to cpi_through, the last day the store has reported."},
        "cpi_through": day,
        "cpi_status": {"enum": ["ok", "at_most", "early", "no_platform_spend", "mixed_currencies", "installs_unknown", "no_installs", "no_spend_in_reported_days"]},
        "revenue": {**number, "description": "Campaign revenue in the spend currency: from one imported aggregate source, or App Store proceeds (net of Apple's commission) converted with exchange_rate."},
        "revenue_usd": {**number, "description": "App Store proceeds for the campaign in USD, as Apple reports them. A lower bound: Apple withholds small rows."},
        "exchange_rate": {**number, "description": "Published USD rate used for the conversion (at most a week older than roas_through)."},
        "trial_starts": {"type": ["integer", "null"], "description": "App Store free trial starts attributed to the campaign; null when Apple lists none."},
        "paid_starts": {"type": ["integer", "null"], "description": "App Store paid subscription starts attributed to the campaign, including trials that converted."},
        "first_opens": {"type": ["integer", "null"], "description": "Android first opens that Google Analytics ties to this link, through first_opens_through. "
                                                                    "An early count: never add it to installs. Null without that connection, on iOS, or when Google lists none."},
        "first_opens_through": day,
        "first_opens_after_play": {"type": ["integer", "null"], "description": (
            "Subset of first_opens strictly after google_play.report_through in this date range. "
            "Show separately from Play installs and CPI. Null without a Play cutoff or observed opens.")},
        "revenue_source": day,
        "roas": {**number, "description": "revenue divided by roas_spend."},
        "roas_spend": {**number, "description": "Spend up to roas_through, the last day with imported campaign revenue."},
        "roas_through": day,
        "roas_status": {"enum": ["ok", "at_least", "exchange_rate_unknown", "no_platform_spend", "mixed_currencies", "revenue_unknown", "overlapping_revenue_sources", "currency_mismatch", "no_spend_in_revenue_days"]}}}


def _import_schema(kind):
    fields = {
        "day": {"type": "string", "format": "date"},
        "channel": {"type": "string", "minLength": 1},
        "campaign": {"type": "string", "minLength": 1},
        "country": {"type": "string", "default": ""},
    }
    required = ["day", "channel", "campaign"]
    if kind == "spend":
        fields.update({
            "ad": {"type": "string", "default": ""},
            "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
            "spend": {"type": "number", "minimum": 0},
            "clicks": {"type": "integer", "minimum": 0},
            "platform": {"enum": ["", "android", "ios"], "default": "", "description": "Which store the spend targeted. Cost per install and return on ad spend are computed only for spend that names a platform."},
        })
        required += ["currency", "spend", "clicks"]
    else:
        fields.update({
            "platform": {"type": "string", "minLength": 1},
            "installs": {"type": "integer", "minimum": 0},
            "revenue": {"type": ["number", "null"], "minimum": 0, "default": None},
            "currency": {"type": "string", "default": "", "description": "Required uppercase three-letter code when revenue is supplied."},
        })
        required += ["platform", "installs"]
    row = {"type": "object", "required": required, "properties": fields}
    if kind == "outcomes":
        row["allOf"] = [{
            "if": {"required": ["revenue"], "properties": {"revenue": {"type": "number"}}},
            "then": {"required": ["currency"], "properties": {"currency": {"pattern": "^[A-Z]{3}$"}}},
        }]
    return {
        "type": "object", "required": ["rows"], "additionalProperties": False,
        "properties": {
            "source": {"type": "string", "minLength": 1, "maxLength": 100, "default": "manual"},
            "rows": {"type": "array", "maxItems": 10000, "items": row},
        },
    }


def _store_models():
    text = {"type": "string"}
    nullable_text = {"type": ["string", "null"]}
    integer = {"type": "integer", "minimum": 0}
    nullable_int = {"type": ["integer", "null"], "minimum": 0}
    def strings(names):
        return {name: text for name in names.split()}
    def array(item):
        return {"type": "array", "items": item}
    def page(name, model):
        return _object({name: array(_ref(model)), "next_offset": nullable_int})
    source = _object(strings("source_id package_name") | {
        "provider": {"const": "google_play"}, "enabled": {"type": "boolean"},
        "binding_revision": {"type": "integer", "minimum": 1},
    })
    snapshot = _object(strings("source_id month breakdown generation content_sha256 object_updated_at") | {
        **{name: integer for name in ("revision", "retrieved_at", "imported_at", "row_count")},
        "metric": {"const": "store_listing_acquisitions"},
        "date_basis": {"const": "store_listing_visit_date"},
        "reported_days": array(text), "coverage": {"enum": ["reported_rows", "empty"]},
        "completeness": {"const": "not_asserted"},
    })
    row = _object({
        "day": text, **{name: nullable_text for name in ("country", "traffic_source", "search_term", "utm_source", "utm_campaign", "conversion_rate")},
        "acquisitions": nullable_int, "visitors": nullable_int,
    })
    job = _object(strings("id product_id source_id month breakdown") | {
        "state": {"enum": ["queued", "retry", "running", "succeeded", "failed", "cancelled", "lease_expired"]},
        **{name: integer for name in ("cycle", "attempts", "max_attempts", "due_at", "created_at", "updated_at")},
        **{name: nullable_int for name in ("lease_until", "last_started_at", "last_finished_at", "last_success_at", "result_revision")},
        "error_code": nullable_text,
    })
    worker = _object({
        "state": {"enum": ["not_configured", "running", "waiting", "stopping", "stopped", "error", "stale"]},
        "last_heartbeat_at": nullable_int, "next_run_at": nullable_int,
        "error_code": {"enum": [None, "configuration", "storage", "internal"]},
    })
    observed_source = _object(source["properties"] | {"worker": _ref("StoreWorker")})
    listing = _object(observed_source["properties"] | {
        "metric": {"const": "store_listing_acquisitions"},
        "date_basis": {"const": "store_listing_visit_date"}, "sync_mode": {"const": "queued"},
    })
    return {
        "StoreSource": source, "StoreObservedSource": observed_source,
        "StoreWorker": worker, "StoreSourceListing": listing,
        "ReportSnapshot": snapshot, "StoreReportRow": row, "StoreJob": job,
        "StoreSources": page("sources", "StoreSourceListing"),
        "StoreReports": page("reports", "ReportSnapshot"), "StoreJobs": page("jobs", "StoreJob"),
        "StoreReportPage": _object({"source": _ref("StoreSource"), "snapshot": _ref("ReportSnapshot"), "rows": array(_ref("StoreReportRow")), "next_offset": nullable_int}),
        "StoreSyncResult": _object({"status": {"enum": ["queued", "unchanged"]}, "jobs": array(_ref("StoreJob")), "message": text}),
    }


def build_openapi():
    """Document REST separately from the JSON-RPC MCP transport."""
    models = {m.__name__: m.model_json_schema() for m in (ProductInput, LinkInput, InstallInput, SourceEnabledInput, StoreSyncInput, AppleProviderTokenInput)}
    models.update(_response_models(models["ProductInput"]))
    models.update({
        "SpendImport": _import_schema("spend"),
        "OutcomeImport": _import_schema("outcomes"),
        "ApplePostback": {"type": "object", "anyOf": [
            {"required": ["jws-string"]}, {"required": ["version", "attribution-signature"]}],
            "description": "Unmodified production AdAttributionKit or SKAdNetwork 4 JSON copy, up to 16 KiB."},
        "Error": {"type": "object", "required": ["error"], "properties": {"error": {"type": "string"}}},
        "ImportResult": {"type": "object", "required": ["imported", "source"], "properties": {"imported": {"type": "integer", "minimum": 0}, "source": {"type": "string"}}},
    })
    paths = {}

    def add(path, method, operation_id, summary, *, body=None, success="200", response_schema=None, parameters=None):
        private = path.startswith("/v1/products")
        params = [{"name": name, "in": "path", "required": True, "schema": {"type": "string"}} for name in ("product_id", "link_id", "slug", "source_id", "month", "breakdown", "period_start") if "{" + name + "}" in path]
        operation = {
            "operationId": operation_id, "summary": summary,
            "security": [{"workspaceBearer": []}] if private else [],
            "parameters": params + (parameters or []),
            "responses": {
                success: _json_response(summary, response_schema),
                "400": _json_response("Invalid request or object unavailable in this workspace.", _ref("Error")),
                "413": _json_response("Body exceeds the service size limit.", _ref("Error")),
            },
        }
        if private:
            operation["responses"]["401"] = _json_response("Missing, wrong, expired or revoked API key.", _ref("Error"))
            if method != "get":
                operation["responses"]["403"] = _json_response("The key can only read.", _ref("Error"))
        if body:
            operation["requestBody"] = {"required": True, "content": {"application/json": {"schema": _ref(body)}}}
        paths.setdefault(path, {})[method] = operation
        return operation

    add("/health", "get", "health", "Public service health", response_schema={"type": "object", "properties": {"status": {"const": "ok"}, "service": {"const": "fpmeasure"}}, "required": ["status", "service"]})
    state = {"type": "string", "enum": ["running", "waiting", "stopping", "stopped", "error", "stale", "missing", "unknown"]}
    add("/health/operations", "get", "operationsHealth", "Public state of scheduled backups and background workers; no data or error details", response_schema={
        "type": "object", "required": ["status", "backups", "workers", "imports"], "additionalProperties": False,
        "properties": {
            "status": {"type": "string", "enum": ["ok", "attention"]},
            "backups": {"type": "string", "enum": ["fresh", "stale", "not_configured"]},
            "workers": {"type": "object", "additionalProperties": False, "properties": {"google_play": state, "app_store": state}},
            "imports": {"type": "object", "additionalProperties": False, "properties": {
                name: {"type": "string", "enum": ["fresh", "stale", "pending", "unknown"]} for name in ("google_play", "app_store")}},
        }})
    add("/v1/products", "get", "listProducts", "List active products in the authenticated workspace", response_schema={"type": "array", "items": _ref("Product")})
    add("/v1/products", "post", "createProduct", "Create or reuse a product; aggregate mode is the default", body="ProductInput", success="201", response_schema=_ref("Product"))
    add("/v1/products/{product_id}", "get", "getProduct", "Read an active product", response_schema=_ref("Product"))
    add("/v1/products/{product_id}", "delete", "archiveProduct", "Archive product and its links, retaining history")
    add("/v1/products/{product_id}/apple-provider-token", "put", "setAppleProviderToken", "Add a missing public Apple provider token; cannot replace an existing token", body="AppleProviderTokenInput", response_schema=_ref("Product"))
    add("/v1/products/{product_id}/links", "get", "listLinks", "List campaign links including archived history", response_schema={"type": "array", "items": _ref("Link")})
    add("/v1/products/{product_id}/links", "post", "createLink", "Create or reuse a shared campaign link", body="LinkInput", success="201", response_schema=_ref("Link"))
    add("/v1/products/{product_id}/links/{link_id}", "delete", "archiveLink", "Archive a campaign link, retaining history")
    add("/v1/products/{product_id}/integration", "get", "getIntegration", "Read capabilities and outstanding verification")
    add("/.well-known/skadnetwork/report-attribution/", "post", "receiveHostedSKANCopy",
        "Receive a production Apple-signed SKAdNetwork 4 copy for an operator-bound app", body="ApplePostback",
        response_schema=_object({"received": {"const": True}}))
    add("/.well-known/appattribution/report-attribution/", "post", "receiveHostedAppleCopy",
        "Receive a production Apple-signed AdAttributionKit copy for an operator-bound app", body="ApplePostback",
        response_schema=_object({"received": {"const": True}}))
    add("/v1/products/{product_id}/ios-postbacks", "post", "receiveIosPostback",
        "Verify an Apple attribution copy forwarded by the app owner's server", body="ApplePostback",
        response_schema=_object({"received": {"const": True}}))
    report = add("/v1/products/{product_id}/report", "get", "getReport", "Read source-labelled acquisition evidence", response_schema=_ref("Report"), parameters=[
        {"name": name, "in": "query", "schema": {"type": "string", "format": "date"}, "description": "Inclusive ISO date; specify both dates for reproducibility."} for name in ("since", "until")
    ] + [{"name": "test_mode", "in": "query", "schema": {"type": "string", "enum": ["true", "false"], "default": "false"}}])
    report["description"] = "Aggregate mode leaves totals.clicks and totals.installs null. Read aggregate_outcomes and spend_rows. Do not add overlapping sources or currencies. Test-mode reports exclude provider imports."
    models.update(_store_models())
    models.update(apple_models())
    add_apple_paths(add)
    base = "/v1/products/{product_id}/store-sources"
    page = [
        {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 100}},
        {"name": "offset", "in": "query", "schema": {"type": "integer", "minimum": 0, "maximum": 100000, "default": 0}},
    ]
    add(base, "get", "listStoreSources", "List provisioned store sources without credentials; no enrollment or schema writes", parameters=page, response_schema=_ref("StoreSources"))
    add(base + "/{source_id}", "get", "getStoreSource", "Read a provisioned source and worker observation without private configuration", response_schema=_ref("StoreObservedSource"))
    add(base + "/{source_id}", "put", "setStoreSourceEnabled", "Enable or disable local sync; retain reports and leave Google permissions unchanged", body="SourceEnabledInput", response_schema=_ref("StoreSource"))
    add(base + "/{source_id}/reports", "get", "listStoreReports", "List separate monthly report snapshots and provenance", parameters=page, response_schema=_ref("StoreReports"))
    add(base + "/{source_id}/jobs", "get", "listStoreSyncJobs", "Read job state and prior success; scheduling is not data freshness", parameters=page, response_schema=_ref("StoreJobs"))
    add(base + "/{source_id}/sync", "post", "requestStoreSync", "Request bounded monthly jobs; requires a configured worker, no immediate network fetch", body="StoreSyncInput", success="202", response_schema=_ref("StoreSyncResult"))
    rows = add(base + "/{source_id}/reports/{month}/{breakdown}", "get", "getStoreReport", "Read one country or traffic_source monthly acquisition snapshot", parameters=[
        page[0] | {"schema": page[0]["schema"] | {"default": 500}}, page[1],
        {"name": "revision", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 999999999}, "description": "Required when offset is nonzero. A changed revision fails; reload page one."},
    ], response_schema=_ref("StoreReportPage"))
    rows["description"] = "month is YYYY-MM. Country and traffic_source views overlap. Acquisitions use store-listing visit dates, not install timestamps; missing values remain null. Row pages pin revision; source/report/job indexes are live. Unknown or repeated query parameters are rejected. No spend, revenue, CPI or ROAS is inferred."
    rows["responses"]["404"] = _json_response("No snapshot stored for this month and breakdown; not proof of zero acquisitions.", _ref("Error"))
    for kind, model in (("spend", "SpendImport"), ("outcomes", "OutcomeImport")):
        add(f"/v1/products/{{product_id}}/imports/{kind}", "post", f"import{kind.title()}", f"Upsert normalized aggregate {kind}", body=model, response_schema=_ref("ImportResult"))
    redirect = add("/r/{slug}", "get", "redirect", "Choose a registered destination or redirect to it", parameters=[{"name": "platform", "in": "query", "schema": {"type": "string", "enum": ["android", "ios", "web"]}}])
    redirect["responses"]["200"] = {"description": "Desktop destination chooser", "content": {"text/html": {"schema": {"type": "string"}}}}
    redirect["responses"]["302"] = {"description": "Registered destination", "headers": {"Location": {"schema": {"type": "string", "format": "uri"}}}}
    event = add("/v1/installs", "post", "recordReferralInstall", "Optional referral event; rejected for aggregate products", body="InstallInput")
    event["description"] = "Requires a valid, unexpired referral token. This endpoint is not part of default aggregate onboarding."
    for operation in (redirect, event):
        operation["responses"]["429"] = _json_response("Public per-peer, per-process rate limit. Retry after the supplied delay.", _ref("Error"))
        operation["responses"]["429"]["headers"] = {"Retry-After": {"schema": {"type": "string"}, "description": "Delay in seconds."}}
    return {
        "openapi": "3.1.0",
        "info": {"title": "InstallTally REST API", "version": "0.1.0", "description": "Completely free aggregate acquisition measurement. The REST API uses an API key; AI assistants connect through MCP with OAuth. Google Play and App Store reports import daily once report access is connected. Bodies: private 1 MiB, public 64 KiB. Imports: at most 10,000 rows, subject to body size. MCP is documented separately in mcp.json."},
        "servers": [{"url": "https://{serviceHost}", "description": "Replace with the API host supplied with your workspace; this is not the marketing-site origin.", "variables": {"serviceHost": {"default": "api.fpmeasure.example"}}}],
        "paths": paths,
        "components": {"securitySchemes": {"workspaceBearer": {"type": "http", "scheme": "bearer", "description": "API key created by a workspace owner in the customer panel, read-only or read and write. Keep it out of browser code and campaign links."}}, "schemas": models},
    }


async def build_mcp_catalog(service):
    mcp = build_mcp(service)
    def dump(items):
        return [item.model_dump(mode="json", by_alias=True, exclude_none=True) for item in items]
    return {
        "name": "InstallTally", "transport": "streamable-http", "path": "/mcp",
        "authentication": {"types": ["workspace-bearer", "oauth2", "workspace-api-key"], "oauth_requires_configuration": True, "oauth_discovery_path": "/.well-known/oauth-authorization-server"},
        "tools": dump(await mcp.list_tools()),
        "resources": dump(await mcp.list_resources()),
        "prompts": dump(await mcp.list_prompts()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("website/static/contracts"))
    args = parser.parse_args()
    # Never open the operator's runtime config, credentials or production database.
    with TemporaryDirectory(prefix="fpmeasure-contract-") as directory:
        service = Service(Path(directory) / "empty.sqlite", "https://api.fpmeasure.example")
        artifacts = {"openapi.json": build_openapi(), "mcp.json": asyncio.run(build_mcp_catalog(service))}
    args.output.mkdir(parents=True, exist_ok=True)
    for name, payload in artifacts.items():
        (args.output / name).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
