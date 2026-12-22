---
title: "REST API reference"
description: "Register products, manage campaign links, import aggregate outcomes and retrieve workspace reports through the authenticated InstallTally REST API."
section: docs
order: 5
---

The API and MCP server call the same product service. The API base URL is `@@API_ORIGIN@@`. Authenticate with an API key. Examples use synthetic data and a placeholder instead of a real key.

[Download the OpenAPI 3.1 contract](/contracts/openapi.json) for request models, response fields, authentication and documented errors. Its server URL matches this website's configured API origin. The contract is tested against the running service and the examples below.

## Authentication

The REST API needs an API key. A workspace owner creates it in the panel:

1. [Sign in](https://app.installtally.com/login), open the workspace and choose **API keys**.
2. Name the key and choose **Read only** or **Read and change data**.
3. Copy the key. It is shown once.

A key works for one year, then stops. You can revoke it earlier. It depends on the person who created it: if they leave the workspace, it stops working, and if they become a viewer, it can only read.

Connecting an AI assistant through [MCP](/docs/mcp/) needs no key: you sign in with Google.

Send the key in this header with every request to `/v1/products` and the paths under it: `Authorization: Bearer YOUR_API_KEY`. Use `Content-Type: application/json` for JSON bodies. Each key belongs to one workspace, so you do not send a workspace ID. [How keys are stored](/docs/security/).

## Routes

| Method | Path | Result |
|---|---|---|
| GET | `/health` | Public service health. |
| GET | `/v1/products` | Active workspace products. |
| POST | `/v1/products` | Create or reuse a product; HTTP 201. |
| GET | `/v1/products/{product_id}` | Product configuration. |
| DELETE | `/v1/products/{product_id}` | Archive product and links; retain history. |
| GET | `/v1/products/{product_id}/links` | Campaign links, including archived history. |
| POST | `/v1/products/{product_id}/links` | Create or reuse a link; HTTP 201. |
| DELETE | `/v1/products/{product_id}/links/{link_id}` | Archive a link; retain history. |
| GET | `/v1/products/{product_id}/integration` | Capabilities and verification requirements. |
| GET | `/v1/products/{product_id}/report` | Acquisition evidence and source rows. |
| POST | `/v1/products/{product_id}/imports/spend` | Upsert normalized aggregate spend. |
| POST | `/v1/products/{product_id}/imports/outcomes` | Upsert normalized aggregate outcomes. |
| GET | `/r/{slug}` | Public destination chooser or HTTP 302 store redirect. |
| POST | `/v1/installs` | Public optional-referral event endpoint; aggregate products reject it. |

Product and link settings cannot be edited or restored through this contract. Identical create requests are idempotent; conflicting settings fail.

## Create a product

```json
{
  "slug": "orbit-notes",
  "name": "Orbit Notes",
  "android_package": "com.example.orbitnotes",
  "timezone": "UTC",
  "currency": "USD",
  "measurement_mode": "aggregate"
}
```

This is a synthetic example. Use your actual app identifiers. Required fields are `slug` and `name`, plus at least one destination: `android_package`, `ios_app_id` or `web_url`. Optional `apple_provider_token` configures Apple campaign links.

Defaults are `timezone="UTC"`, `currency="USD"` and `measurement_mode="aggregate"`. A slug uses 2–63 lowercase letters, digits or hyphens. Currency is a three-letter uppercase code. Unknown product fields and incorrect input types are rejected.

## Create a link

POST to the product's `/links` path:

```json
{
  "name": "Launch test",
  "channel": "newsletter",
  "country": "US",
  "ad": "launch-intro",
  "test_mode": true
}
```

All fields except `test_mode` are required; its default is false. Start with a test link. Store its returned link URL rather than constructing a slug yourself. The redirect accepts an optional `platform=android`, `ios` or `web` query. Desktop visitors without a platform selection see a destination chooser.

## Import outcomes

POST to `/imports/outcomes`:

```json
{
  "source": "synthetic-play-report",
  "rows": [{
    "day": "2026-10-01",
    "channel": "newsletter",
    "campaign": "launch-week",
    "country": "US",
    "platform": "android",
    "installs": 42,
    "revenue": null,
    "currency": ""
  }]
}
```

Use this only as a payload example, never as production data. Required outcome values are `day`, `channel`, `campaign`, `platform` and nonnegative integer `installs`. Country may be empty. Revenue is optional; if supplied, it must be finite and nonnegative with an uppercase currency code.

The generic `installs` field does not represent every possible store metric. Verify that your chosen acquisition definition is suitable before normalizing it. Do not upload install-button clicks, suppressed values or missing counts as completed installations.

## Import spend

POST a `source` and `rows` to `/imports/spend`. Each row has `day`, `channel`, `campaign`, `ad`, `country`, `currency`, `spend` and `clicks`. Ad and country may be empty. Spend is a finite nonnegative number and clicks a nonnegative integer.

Both import endpoints return an object such as `{"imported": 1, "source": "synthetic-play-report"}`. Repeating the same product/source/date/dimension key replaces its values. Changing a source or dimension creates a different series. Do not send customer records.

## Read a report

Use `?since=2026-10-01&until=2026-10-07&test_mode=false` to select a date range and normal reporting. Dates are inclusive ISO dates. An omitted bound is unbounded; omitting both includes all stored history. Specify dates for reproducible comparisons. Test mode accepts only `true` or `false`.

In aggregate mode, `totals.clicks` and `totals.installs` are null. Read `aggregate_outcomes` for provider evidence and `spend_rows` for costs. Keep overlapping sources and currencies separate. Unknown revenue remains null. Test-mode reports exclude normal imported outcomes and spend.

## Store reports

These operations require store-report support in the deployment and an authorized source provisioned by an operator. They are included in the generated OpenAPI contract. On the hosted service, a Google Play source with read access to the app's Play Console reports imports them and refreshes them daily; this has run for one live app since early November 2026. They use the same workspace authentication boundary as the other product endpoints. The customer panel uses its private session boundary; MCP OAuth read/write grants are separate from REST bearer credentials.

Paths below are relative to `/v1/products/{product_id}/store-sources`:

| Method and path | Result |
|---|---|
| `GET` at the base path | `sources` and `next_offset`; an unconfigured product returns an empty list. |
| `GET /{source_id}` | Source identity, enabled state and worker observation without bucket or credential configuration. |
| `PUT /{source_id}` | Set `enabled` with a JSON boolean. Reports are retained. |
| `GET /{source_id}/reports` | Monthly snapshot metadata, coverage, revision and retrieval time. |
| `GET /{source_id}/reports/{month}/{breakdown}` | One snapshot plus a bounded page of reported rows. |
| `GET /{source_id}/jobs` | Actual attempt state, errors and prior success metadata. |
| `POST /{source_id}/sync` | HTTP 202 with per-object job states; no synchronous Google fetch. |

`month` is `YYYY-MM`; `breakdown` is `country` or `traffic_source`. List endpoints default to 100 items; row reads default to 500. `limit` is 1–1,000 and `offset` is 0–100,000. Numeric query options accept at most nine decimal digits. Repeated or unknown pagination parameters are rejected. Indexes are live views; a final candidate page can be empty. Row pages require the first page's `revision` whenever `offset` is nonzero. A correction causes a 400 reload error instead of mixing report versions. A valid source with no stored snapshot for that selection returns 404; this never means zero acquisitions.

The sync body contains `months` (1–24 unique month strings), optional `breakdowns` (one or both supported values; defaults to both), and optional boolean `force` (default false). The response has `status: "queued"` when selected jobs are queued, or `"unchanged"` otherwise, plus every selected job's actual state. This does not prove fresh data or an installed scheduler. Force can retry terminal jobs after access repair or refresh completed ones, but cannot steal a live attempt, reset active backoff or re-enable a disabled source.

Source listings and source detail include `worker`: `state`, nullable `last_heartbeat_at` and `next_run_at` (Unix seconds), and nullable `error_code`. States are `not_configured`, `running`, `waiting`, `stopping`, `stopped`, `error` and `stale`. A heartbeat older than the 180-second ownership lease is stale. `next_run_at` is the planned next check, not a report delivery promise. A waiting worker may have failed jobs or disabled sources; inspect job errors and each report's `retrieved_at` separately. Runtime errors expose only `configuration`, `storage` or `internal`, without paths or credentials. These observations are available only to the source's authorized workspace. One-off operator batches do not publish automatic-worker heartbeats.

Store-listing acquisitions use visit dates and remain distinct from install-button clicks and generic install imports. Alternative breakdowns overlap. Counts can be null, decimal conversion rates are strings, and `completeness: "not_asserted"` means omitted dates cannot be assumed zero. Provider object timestamps describe the file, not guaranteed data completeness. No revenue or ad-level attribution is inferred.

Source credentials and enrollment are outside this REST API. Owners use the [private Google Play panel](/docs/google-play/) to connect, replace or disconnect credentials. Workspace bearers and MCP grants cannot call the private credential routes. Disabling a source prevents future commits and invalidates pending attempts; it does not revoke Google permissions. Reading an unconfigured product does not create provider tables or perform network requests.

## App Store report reads

Apple reports use separate paths under `/v1/products/{product_id}/app-store-sources`. These endpoints share the workspace bearer boundary above. They perform no provider requests, initialize no Apple tables and expose no credential controls. On the hosted service, an App Store source imports Apple's daily reports for one live app; the first one was imported on 29 November 2026.

| Method and path | Result |
|---|---|
| `GET` at the base path | `sources` and nullable `next_after`; includes variant, granularity, privacy and worker/discovery observations. |
| `GET /{source_id}` | One source and distinct worker/discovery status. |
| `GET /{source_id}/periods` | Source metadata, `periods` and nullable `next_before`. |
| `GET /{source_id}/periods/{period_start}` | Source, snapshot provenance and a bounded page of download-event rows. |
| `GET /{source_id}/jobs` | Instance attempts, nullable `next_before` cursor and `queue_state`. |

`period_start` and period `before` cursors are ISO dates. Source lists accept `after`; period lists accept `before`. Jobs accept `before_processing_date` and `before_instance_id` together, using the values returned in `next_before`. Lists default to 100 items and period rows to 500. `limit` is 1–1,000. Row `offset` is 0–100,000; a nonzero offset requires the first page's `revision`. Numeric query values contain at most nine decimal digits. Repeated or unknown parameters are rejected. Indexes are live; a correction invalidates older row revisions with 400. An authorized source with no stored period returns 404, which does not mean zero downloads.

Snapshots keep event-period bounds, provider processing date, instance identity, revision, retrieval/import times and `completeness: "not_asserted"`. Counts preserve first-time downloads, redownloads, updates and restores as separate types. Detailed provider noise can produce negative counts; null or missing data is not zero. Standard/detailed and daily/weekly/monthly sources overlap and must not be summed. The API does not infer installs, first opens, spend, revenue or ROAS.

Source observations separate worker heartbeat from discovery attempts. Job summaries report the number of represented, replaced and older periods. A successful empty instance does not establish a new period or complete coverage. `queue_state: "not_configured"` explicitly distinguishes missing queue storage from a configured empty queue. Paused or disconnected sources retain historical reports. Credential upload, rotation, pause/resume and disconnect belong to the private owner application, outside this REST API and MCP.

## Optional referral events

The public `/v1/installs` endpoint accepts `product_id`, `installation_id`, `platform` and `referral_token`. It is for explicitly selected referral mode only, requires a valid unexpired referral, and is rejected for aggregate products. Do not call it from a default no-SDK integration.

## Errors and limits

| Status | Meaning |
|---|---|
| 400 | Something in the request is wrong: the JSON, a date, the import type, or a product or link ID that is archived or not in your workspace. |
| 401 | The API key is missing, wrong, expired or revoked, or the person who created it left the workspace. |
| 403 | The key cannot change data. Either it is read-only, or the person who created it is now a viewer. Ask a workspace owner to create one with write access. |
| 413 | Request body exceeds the service limit. |
| 429 | Too many requests to a public campaign link or the install event endpoint. Wait for the number of seconds in `Retry-After`. |

Service errors use `{"error": "message"}`. Private request bodies are limited to 1 MiB and public bodies to 64 KiB. Imports accept at most 10,000 rows; body size may require a smaller batch. Campaign link redirects are limited to 6,000 requests per peer per minute and public event requests to 60 requests per peer per minute, per process. Hosting may impose additional limits.

Imported rows are validated before the batch is written. Retry with stable source/dimension keys. Archiving is not permanent erasure.

For agent access, read the [MCP reference](/docs/mcp/).


## Complete a missing iOS provider token

`PUT @@API_ORIGIN@@/v1/products/{product_id}/apple-provider-token` accepts an object with one string field, `apple_provider_token`. It only adds an initial public tag to an iOS app. Identical retries are safe; changing an existing tag is rejected. Product identity, links and reports are retained. It uses the same workspace bearer boundary as other management routes. The private panel checks the current account role and CSRF proof separately.
