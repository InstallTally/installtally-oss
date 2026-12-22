# fpmeasure public website

English SvelteKit 3 site, prerendered to `build/`, with reviewed Markdown under `src/content/`. Python continues to own the service API and MCP. The future authenticated Svelte application is a separate deployment on `app.<domain>`.

## Run locally

Use Node 24 (or a supported version from `package.json`). From `website/`:

```sh
npm ci
npm run check
npm run build
npm test
npm run preview -- --port 4175
```

For content development, use `npm run dev`. On this workstation, prepend `/opt/homebrew/opt/node@24/bin` to `PATH`; the system Node version is older than this project's requirement.

The page content is present in the initial HTML. Public routes disable client rendering; navigation and FAQ disclosures work without JavaScript. Fonts are bundled locally. No analytics pixels or third-party font requests are included.

## Content and contracts

Each public `.md` file has `title`, `description`, `section` and optional `order` frontmatter. Its filename becomes the URL. The page template renders the H1, so content starts with prose or H2. Only this reviewed content directory is used; repository operational docs and reports must never be published.

The Vite build generates `.generated-static/` from the explicit `static/` directory and public Markdown, replacing this generated directory on every run. It contains Markdown alternates, sitemap, robots and llms files. Do not edit generated files. The `@@API_ORIGIN@@` and `@@MCP_URL@@` tokens resolve through the same function before Markdown rendering and text generation, keeping HTML and retrieval artifacts aligned. The build also sets the generated OpenAPI server URL; reviewed schema definitions in `static/contracts/` remain unchanged.

Link previews use the checked-in 1200×630 `static/social.png`, rendered from `static/social.svg`. Open Graph and Twitter image tags share the configured canonical origin and describe the actual raster dimensions and image text. To update the raster after changing its SVG source, use `rsvg-convert static/social.svg --output static/social.png` with librsvg, inspect the image, then rebuild and test. Rendering is an asset-maintenance step; ordinary builds need no image converter.

From the repository root, regenerate public contracts after API or MCP changes:

```sh
uv run python -m fpmeasure.public_contracts
uv run pytest -q tests/test_public_contracts.py
```

This uses an empty temporary database, never production credentials. Check the generated `static/contracts/` files into version control. Tests compare REST routes, runtime request models, executed Markdown examples, response shapes and the actual MCP HTTP tool list. Updating JSON by hand does not satisfy the contract checks.

## Production configuration

`PUBLIC_SITE_URL` is the single canonical HTTPS origin. It must contain no credentials, path, query or fragment. The default `https://fpmeasure.example` is intentionally a preview placeholder. Preview builds emit `noindex` and disallow crawling.

`PUBLIC_API_ORIGIN` is the separate bare HTTPS service origin, without `/mcp`. The website appends `/mcp` for Codex/Claude examples. It updates rendered docs, downloadable Markdown, llms text and the built OpenAPI server URL together. Its preview default is `https://api.fpmeasure.example`; no credential belongs in this variable. Vite reads it from the build environment or a local `.env` file. See [.env.example](.env.example) for the current Railway service address. Marketing and application domains remain independent.

For a preview using the current backend:

```sh
PUBLIC_API_ORIGIN=https://attribution-production-c1fb.up.railway.app npm run build
PUBLIC_API_ORIGIN=https://attribution-production-c1fb.up.railway.app npm test
```

After a domain change, update the build environment, rebuild and deploy the static output. A runtime-only variable cannot change already generated HTML. Restart the dev server after editing its `.env` file. This variable documents where to connect; it does not change backend DNS, its OAuth resource identity or client registrations.

Set `SITE_RELEASE=true`, the verified real `PUBLIC_SITE_URL` and `PUBLIC_API_ORIGIN` for a release. A release build refuses missing/placeholder domains or non-HTTPS origins. Domain ownership, operator/contact details, indexing verification and deployment smoke tests are release gates in [the workflow](../docs/launch/workflow.md); a successful local build does not satisfy them.

Serve static files from `build/`. Do not use an SPA fallback: unknown routes must return HTTP 404. Configure host-level HTTPS, canonical redirects, response headers, caching and Markdown/JSON MIME types during deployment. Markdown alternates should canonicalize to their HTML pages using HTTP `Link` headers; add `X-Robots-Tag: noindex` to text/schema downloads. These hosting settings are not inferred from the preview server.

The public site currently explains provisioned workspace access. It must not advertise public signup, OAuth or automatic store sync as released until those flows are implemented and verified. The published API contract points to `PUBLIC_API_ORIGIN`, independently of the marketing host. Bearers stay in the user's private client configuration.

## IndexNow

IndexNow tells Bing, Yandex, Seznam and Naver about new or changed pages. Google does not use it, so the sitemap stays. The public key file is `static/7c3e9a41b5d84f02a6e1c8d93b70f5a2.txt`, served at `https://installtally.com/7c3e9a41b5d84f02a6e1c8d93b70f5a2.txt`. The key is public by design.

**After each deploy that adds or changes pages**, once the new build is live, run from `website/`:

```sh
node scripts/submit-indexnow.mjs --dry-run   # reads the live sitemap, sends nothing
node scripts/submit-indexnow.mjs             # POSTs every sitemap URL to https://api.indexnow.org/indexnow
```

The script exits with an error on any answer other than 200 or 202. Record the date, URL count and response in the release log.

## Verification status

See [verification-launch.json](../docs/verification-launch.json) for dated results and [local website acceptance](../todos/001-complete-p1-public-svelte-website.md). Isolated Chrome now verifies 1440/390 px layouts, keyboard skip-link/CTA navigation and native FAQ controls. Homepage/sample, quickstart and Codex screenshots were inspected. All 21 current built HTML documents have no executable scripts; current static acceptance passes 40 cases including raster preview metadata. These local checks do not verify physical devices or hosted publication.

The current dependency audit reports four low-severity findings related to transitive `deepmerge` prototype poisoning during object merging. No moderate/high/critical findings were reported. This site deploys static output, not the build dependencies; build configuration must remain trusted. Do not use the audit's suggested major downgrade as an automatic fix.
