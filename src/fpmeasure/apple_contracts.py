"""Public schemas and fixed read paths for the Apple report API."""


def _object(properties):
    return {"type": "object", "properties": properties, "required": list(properties)}


def _ref(name):
    return {"$ref": "#/components/schemas/" + name}


def _array(name):
    return {"type": "array", "items": _ref(name)}


def apple_models():
    text = {"type": "string"}
    optional_text = {"type": ["string", "null"]}
    integer = {"type": "integer", "minimum": 0}
    optional_int = {"type": ["integer", "null"], "minimum": 0}
    day = {"type": "string", "format": "date"}
    source = _object(
        {
            "source_id": text,
            "app_id": text,
            "provider": {"const": "app_store"},
            "variant": {"enum": ["standard", "detailed"]},
            "granularity": {"enum": ["DAILY", "WEEKLY", "MONTHLY"]},
            "privacy": {"enum": ["standard_aggregate", "thresholded_and_noised"]},
            "enabled": {"type": "boolean"},
            "binding_revision": {"type": "integer", "minimum": 1},
            "created_at": integer,
        }
    )
    discovery = _object(
        {
            "state": {
                "enum": [
                    "not_configured",
                    "pending",
                    "disconnected",
                    "paused",
                    "discovering",
                    "ready",
                    "error",
                    "interrupted",
                ]
            },
            **{
                k: optional_int
                for k in (
                    "last_started_at",
                    "last_finished_at",
                    "last_success_at",
                    "next_discovery_at",
                    "instance_count",
                )
            },
            "error_code": optional_text,
        }
    )
    period = _object(
        {
            "period_start": day,
            "period_end": day,
            "processing_date": day,
            "instance_id": text,
            "content_sha256": text,
            "revision": {"type": "integer", "minimum": 1},
            **{k: integer for k in ("retrieved_at", "imported_at", "row_count")},
            "metric": {"const": "app_store_download_events"},
            "date_basis": {"const": "event_period_start"},
            "completeness": {"const": "not_asserted"},
            "coverage": {"const": "reported_rows"},
        }
    )
    row = _object(
        {
            "period_start": day,
            "period_end": day,
            "download_type": {
                "enum": [
                    "first_time_download",
                    "redownload",
                    "manual_update",
                    "auto_update",
                    "restore",
                ]
            },
            **{
                k: optional_text
                for k in (
                    "app_version",
                    "device",
                    "platform_version",
                    "source_type",
                    "page_type",
                    "pre_order",
                    "territory",
                    "source_info",
                    "campaign",
                    "page_title",
                )
            },
            "count": {
                "type": ["integer", "null"],
                "description": (
                    "Detailed counts may be negative because of provider privacy "
                    "noise. Null/absent data is never zero."
                ),
            },
        }
    )
    cursor = _object({"processing_date": day, "instance_id": text})
    job = _object(
        {
            **{k: text for k in ("id", "product_id", "source_id", "instance_id")},
            "processing_date": day,
            "state": {
                "enum": [
                    "queued",
                    "retry",
                    "running",
                    "succeeded",
                    "failed",
                    "cancelled",
                    "lease_expired",
                ]
            },
            **{
                k: integer
                for k in (
                    "cycle",
                    "attempts",
                    "max_attempts",
                    "due_at",
                    "created_at",
                    "updated_at",
                )
            },
            **{
                k: optional_int
                for k in (
                    "lease_until",
                    "last_started_at",
                    "last_finished_at",
                    "last_success_at",
                )
            },
            "error_code": optional_text,
            "result": {
                "anyOf": [
                    {"type": "null"},
                    _object(
                        {
                            "status": {"enum": ["imported", "unchanged"]},
                            **{
                                k: integer
                                for k in (
                                    "reported_period_count",
                                    "replaced_period_count",
                                    "older_period_count",
                                )
                            },
                        }
                    ),
                ]
            },
        }
    )
    return {
        "AppleSource": source,
        "AppleDiscovery": discovery,
        "ApplePeriod": period,
        "AppleReportRow": row,
        "AppleJob": job,
        "AppleObservedSource": _object(
            source["properties"]
            | {
                "metric": {"const": "app_store_download_events"},
                "date_basis": {"const": "event_period_start"},
                "worker": _ref("StoreWorker"),
                "discovery": _ref("AppleDiscovery"),
            }
        ),
        "AppleSources": _object(
            {"sources": _array("AppleObservedSource"), "next_after": optional_text}
        ),
        "ApplePeriods": _object(
            {
                "source": _ref("AppleSource"),
                "periods": _array("ApplePeriod"),
                "next_before": optional_text,
            }
        ),
        "ApplePeriodPage": _object(
            {
                "source": _ref("AppleSource"),
                "snapshot": _ref("ApplePeriod"),
                "rows": _array("AppleReportRow"),
                "offset": integer,
                "next_offset": optional_int,
            }
        ),
        "AppleJobs": _object(
            {
                "jobs": _array("AppleJob"),
                "next_before": {"anyOf": [{"type": "null"}, cursor]},
                "queue_state": {"enum": ["ready", "not_configured"]},
            }
        ),
    }


def add_apple_paths(add):
    base = "/v1/products/{product_id}/app-store-sources"

    def query(name, schema, description=""):
        return {
            "name": name,
            "in": "query",
            "schema": schema,
            "description": description,
        }

    limit = query(
        "limit", {"type": "integer", "minimum": 1, "maximum": 1000, "default": 100}
    )
    day = {"type": "string", "format": "date"}
    text = {"type": "string", "maxLength": 200}
    for suffix, name, description, model, params in [
        (
            "",
            "listAppStoreSources",
            "List Apple sources and worker/discovery status; no provider I/O",
            "AppleSources",
            [
                limit,
                query(
                    "after", {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,62}$"}
                ),
            ],
        ),
        (
            "/{source_id}",
            "getAppStoreSource",
            "Read Apple source identity, privacy and scheduling without credentials",
            "AppleObservedSource",
            [],
        ),
        (
            "/{source_id}/periods",
            "listAppStorePeriods",
            "List stored Apple periods and correction provenance, newest first",
            "ApplePeriods",
            [limit, query("before", day)],
        ),
        (
            "/{source_id}/jobs",
            "listAppStoreSyncJobs",
            "Read Apple attempts; empty instances do not establish report periods",
            "AppleJobs",
            [
                limit,
                query(
                    "before_processing_date",
                    day,
                    "Supply both cursor fields from next_before.",
                ),
                query("before_instance_id", text, "Requires before_processing_date."),
            ],
        ),
        (
            "/{source_id}/periods/{period_start}",
            "getAppStorePeriod",
            "Read one revision-pinned Apple download-event period",
            "ApplePeriodPage",
            [
                limit | {"schema": limit["schema"] | {"default": 500}},
                query(
                    "offset",
                    {"type": "integer", "minimum": 0, "maximum": 100000, "default": 0},
                ),
                query(
                    "revision",
                    {"type": "integer", "minimum": 1, "maximum": 999999999},
                    "Required after page one. Reload page one after a correction.",
                ),
            ],
        ),
    ]:
        operation = add(
            base + suffix,
            "get",
            name,
            description,
            parameters=params,
            response_schema=_ref(model),
        )
        operation["description"] = (
            "Reads never "
            "initialize Apple tables or fetch from Apple. Unknown/repeated query "
            "parameters fail. Indexes are live; row pages require a pinned revision. "
            "Standard/detailed and daily/weekly/monthly sources overlap. Counts "
            "retain event types, nulls and provider privacy noise; they are not "
            "first opens, exact installations, revenue or ROAS. Worker/discovery "
            "health is separate from report retrieval and completeness. Provider "
            "keys and control actions belong only to the private owner application."
        )
        if "{period_start}" in suffix:
            operation["responses"]["404"] = {
                "description": "No stored period; not proof of zero download events.",
                "content": {"application/json": {"schema": _ref("Error")}},
            }
