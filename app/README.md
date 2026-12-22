# fpmeasure customer application

SvelteKit 3 with server-rendered pages and ordinary HTML forms. Python remains the source of account authorization and report calculations. No application key or session token is exposed to browser JavaScript; client-side rendering is disabled. Apple discovery has a same-origin script that keeps the selected file in its native input between read-only steps. Without JavaScript those steps use ordinary POSTs and require selecting the file again. Neither flow uses browser storage for keys.

## Local setup

Use Node 24 (or the supported version in `package.json`). The backend dependencies come from the repository root: `uv sync --frozen`. In `app/`, run:

```sh
npm ci
npm run check
ORIGIN=http://127.0.0.1:4176 npm run build
npm test
```

Tests start their own disposable backend and app; port 4176 must be free. For another loopback port, build with that origin first. Do not run acceptance tests against production.

Set these environment variables for the application server:

| Variable | Value |
|---|---|
| `ORIGIN` | Exact application origin, normally `https://app.<domain>`; set the same value at build time and runtime |
| `FPMEASURE_SERVICE_URL` | Backend HTTPS origin |
| `FPMEASURE_APP_KEY` | Private application key matching the backend's optional `browser.application_key` |
| `FPMEASURE_IDENTITY_ORIGIN` | HTTPS origin of the configured provider's authorization endpoint; also allowed for the login form redirect by CSP |
| `FPMEASURE_WEBSITE_URL` | Optional real public website origin for the documentation link |
| `HOST`, `PORT` | Adapter binding; use `127.0.0.1` locally and the platform's assigned port in deployment |
| `BODY_SIZE_LIMIT` | Set to `1M` for aggregate report forms |

Literal loopback HTTP origins are allowed for the app/backend during local testing. External origins require HTTPS and cannot include credentials, paths, queries or fragments. Production cookies use the `__Host-` prefix, Secure, HttpOnly, SameSite=Lax and path `/`, with no Domain attribute. Local HTTP uses separate development cookie names. There are no placeholder production defaults; missing configuration returns 503.

Configure the backend as described in [the private browser API contract](../docs/launch/browser-api.md). Register `ORIGIN/auth/callback` with the real provider. Then run `npm start`. The Node adapter in this pinned SvelteKit 3 version uses the compiled `paths.origin`; changing runtime `ORIGIN` alone is insufficient. Mismatched configuration returns 503. Rebuild for a different public origin. Provider registration, public DNS and production deployment are separate release steps; this repository does not create an identity-provider account.

## Verification

`npm test` includes unit tests for configuration, cookies, throttling and form proofs, plus HTTP acceptance tests against the built Node application and a disposable Python backend. The provider fixture signs real RSA ID tokens and checks the code verifier; it is isolated under `tests/` and excluded from the container. It is not a real identity provider or a browser engine.

The 23 local tests exercise login/callback cookies, workspace/product/link creation, aggregate import and report filtering, membership changes, viewer denial, malformed input, logout/revoked-session rejection, anti-caching and credential exclusion from public assets. Consent tests cover return through signed login, workspace creation, explicit read/write choices, denial, request/account substitution, CSRF, token exchange, MCP access and revocation. Tests also verify an iOS campaign redirect and its public provider tag without visiting Apple. Store-report tests cover source discovery, country/traffic-source selection, version-pinned row pagination, null counts, escaped dimensions, viewer/CSRF denial, explicit retry, disable-and-retain, and a queued first import with no snapshot. Customer connection tests cover owner-only key upload/replacement/disconnect, malformed/oversized files, acknowledgment, stale revisions and secret exclusion. Apple acceptance additionally covers request/report discovery through HTML and JSON, empty results, immutable binding, paused rotation, resume and retaining the managed source after a failed POST. A built-asset test checks fonts against the actual self-only CSP. The store suite restarts only its disposable app process to isolate the earlier sign-in rate budget; production throttling is unchanged. Examples and test reports are synthetic. Chrome connection-form checks are recorded below; actual provider recovery and hosted operation remain separate.

Provisioned Google Play sources appear on the product page. The source view keeps store-listing visit-date acquisitions separate from generic imported install totals; no revenue or ad-level attribution is inferred. Owner/editor controls can request jobs or enable/disable local sync. The automatic-worker observation shows its state, last heartbeat and next planned check separately from job results and report retrieval dates. Stale, unconfigured and error states do not imply zero acquisitions. Built HTTP acceptance checks include an expired worker heartbeat and an unassigned source. A queue request is not proof of an active worker. See the [worker contract](../docs/launch/google-play-worker.md).

Optional backend `customer_google_play` configuration enables the owner's Connect Google Play flow for Android products. The private form accepts a dedicated service-account JSON file, explains Google's account-wide read-only permission, encrypts custody in the backend and supports revision-checked replacement/disconnect. It never sends the key to MCP or renders it back into HTML. Configure encryption and the same-volume worker as described in [customer connections](../docs/launch/google-play-connections.md); there are no new frontend secrets or environment variables. Customer mode and the separate operator-file runtime cannot be enabled together. Saving a key does not verify Google access.

Optional `customer_app_store` enables owner-only App Store connections for products with an Apple app ID. Owners select an existing request/report, save a team key, pause/resume imports, replace the key or disconnect. Standard reports use daily granularity; detailed reports allow daily/weekly/monthly, with privacy noise and overlapping totals explained. Keys are submitted only to explicit private server routes and never echoed in action data, URLs or HTML. Discovery allows the backend's 60-second deadline. See [Apple controls and Chrome evidence](../docs/launch/app-store-connections.md#svelte-owner-flow-and-chrome-acceptance). Typed [private report/status API and MCP reads](../docs/launch/app-store-read-api.md) and Svelte analytics views are implemented locally. Viewers can inspect source/period/job status, revision-pinned rows, negative/null counts and escaped dimensions; owner key controls remain separate. Built HTTP acceptance and desktop/mobile Chrome keyboard checks pass; exact evidence and screenshots are in that contract. Saving a key does not prove a successful import.

## Deployment

Build with the application directory as its context: `docker build --build-arg ORIGIN=https://app.YOUR_DOMAIN -t fpmeasure-app app` from the repository root, substituting the verified public origin. This build argument is public configuration; never pass backend keys or provider secrets as build arguments. The image copies only the reviewed app source/static files and dependencies, then runs the built Node server as the non-root `node` user. It does not contain repository reports, runtime credentials, SQLite files, or the test identity provider. The container build remains NOT RUN: the local Docker daemon was unavailable during verification on 2026-11-02. A local Node build alone is not container evidence.

Run this service on `app.<domain>`, independently of the static public site and Python API volume. Configure secrets through the hosting provider. Set a fixed `ORIGIN`; do not derive it from an arbitrary Host header. Login throttling uses a short-lived salted peer hash in bounded process memory (10 starts per peer and 100 globally per minute). Verify proxy address handling before launch: Svelte's trusted client-address configuration must match the actual proxy, and the edge must overwrite any trusted forwarding header. Multiple workers need a shared/edge rate limit. No peer address is written to application storage.

Every dynamic app response is private/no-store and noindex. Responses use `Referrer-Policy: strict-origin`: paths and queries stay out of referrers while native form submissions retain their same-origin `Origin` proof. The previous `no-referrer` policy caused a real Chrome login POST to be rejected. HTTP regression and an isolated Chrome 156 engine rerun now pass: the native form reaches fixture authorization and the signed fixture callback establishes a session. This does not verify a real provider. See the [Fetch Origin-header algorithm](https://fetch.spec.whatwg.org/#append-a-request-origin-header). Session secrets stay out of URLs. A failed report request remains an error, never a synthetic-data fallback. Aggregate imports and the Google Play candidate are locally implemented; hosted automatic store ingestion remains unverified and Apple automation unfinished.

The same Chrome session verified connection upload, required-checkbox keyboard submission, replacement, disconnect and report navigation. Desktop 1440×1000 and mobile 390×844 viewport layouts were inspected without horizontal overflow. It used a disposable synthetic backend and a generated key with no cloud authority. Native OAuth consent now also passes a separate [Chrome fixture exercise](../docs/launch/mcp-client-verification.md#chrome-consent-token-exchange-and-revocation--2026-11-03), including token exchange, read/write selection, denial and UI revocation. Physical mobile devices and the operating-system file picker remain unverified. [Exact evidence and remaining gates](../docs/launch/google-play-connections.md#chrome-engine-acceptance).

The login page's CSP allows the configured identity origin in addition to self for form redirects. The consent page allows its backend-validated registered callback origin and, to add another account, the identity origin; `/connections` and the page that follows it, `/connections/account/…`, allow the identity origin for the same reason; other pages retain self-only form actions. This accounts for [browser differences in CSP form-action redirect handling](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/form-action). The server independently checks redirect destinations.

## Container verification

A clean Linux ARM64 Docker build exposed missing Node type declarations. The explicit pinned development dependency fixes the eight-error build; Svelte check and the image now build successfully. The final non-root image passes 18 built HTTP scenarios; the full host suite passes 24. See [exact RED/GREEN, image identities and runtime limits](../docs/launch/container-verification.md). Rebuild with your real app ORIGIN. AMD64 emulation now also passes; native x86 hardware and real IdP/hosted verification remain separate.

## MCP consent and connections

One account can manage multiple apps in a workspace and belong to multiple workspaces. Each app is a distinct product with separate store identifiers, links, sources and reports; workspace membership governs access to all its apps. Separate workspaces are appropriate when teams need different permissions. Built HTTP acceptance creates two apps from one account, imports different campaigns/counts and verifies each report/link view excludes the other app. This acceptance passed against existing behavior on its first run; no feature implementation or artificial RED is claimed. Current suite: 24 PASS (`/tmp/fpmeasure-multi-app-acceptance.log`).

Local [HTTPS browser verification](../docs/launch/https-verification.md) also passes native fixture login, workspace/app creation, aggregate reporting, host-only Secure cookies, CSRF/Origin rejection and logout across separate app/API loopback hosts. Public certificates, final sibling domains and the hosted proxy still require release acceptance.

The backend can now start [without legacy workspace bearer mappings](../docs/launch/oauth-only-runtime.md) when MCP OAuth is enabled. All 24 built app acceptance cases also pass against that OAuth-only backend (`/tmp/fpmeasure-oauth-only-app.log`). App-key/session/CSRF boundaries remain required; MCP tokens do not authorize the legacy REST surface.

`/oauth/authorize` handles ten-minute requests from the configured backend. A separate host-only HttpOnly cookie binds the request to the browser before login, then to the exact OIDC login transaction. An authenticated view binds the account. No arbitrary `next` URL or account ID is accepted. The page displays the registered client/callback and workspace, defaults to read access, and requires an explicit checkbox for requested write access. The backend rechecks membership and atomically consumes approval or denial. Creating a workspace does not itself approve a connection.

`/connections` shows only the signed-in account's grants, with original consent separate from current effective access. Revocation requires the session and CSRF proof and invalidates access/refresh credentials. No token appears in HTML. With OAuth disabled, this page explains that the server uses provisioned access.

OAuth runtime activation is optional through `browser.oauth.clients` and/or `browser.oauth.cimd: true` in the private backend configuration; see [the backend contract](../docs/launch/browser-api.md). Static registrations and protected CIMD resolution support public clients. The consent page asks users to check the client ID and callback because a client-supplied name is not a trust endorsement. [Local actual-client evidence](../docs/launch/mcp-client-verification.md) now includes Codex login/tool/revoke and Claude login/health/revoke; Claude tool invocation and hosted browser/provider acceptance remain open. Local implementation does not make OAuth available on the deployed service.

## Data presentation

Rows retain source, platform, campaign, date and currency. Zero is displayed only when actually imported. Null revenue is “Not reported”; absent/suppressed/delayed rows are not converted to zero. The panel does not add overlapping source counts or calculate an unsupported cross-source CPI/ROAS. Dates are passed to the Python report without reimplementing its calculations. Membership administration addresses existing verified account IDs; email invitations are not implemented.
