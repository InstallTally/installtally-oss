# InstallTally

[![CI](https://github.com/InstallTally/installtally-oss/actions/workflows/ci.yml/badge.svg)](https://github.com/InstallTally/installtally-oss/actions/workflows/ci.yml)

Measure app acquisition with shared campaign links and aggregate store reports. The default flow needs no attribution SDK. Use [InstallTally Cloud](https://installtally.com) or inspect the code behind the reports.

## Add the optional iOS package

In Xcode choose **File → Add Package Dependencies**, enter
`https://github.com/InstallTally/installtally-oss.git` and link **InstallTally** to your app.
Use a reviewed revision containing the root Package.swift. See the
[Swift setup and lifecycle example](docs/ios-attribution.md#swift-package-manager)
for iOS 16.1 or later. This product builds only the Apache-2.0 Swift SDK and its privacy manifest.

## Follow a campaign through the code

Teams that control an iOS app can also [receive signed Apple attribution copies](docs/ios-attribution.md). The optional native package and server relay keep delayed signals separate from store downloads and proceeds.

1. [Create a link and redirect visitors](src/fpmeasure/service.py) to the appropriate store.
2. Import [store reports](src/fpmeasure/store_reports.py) and [ad spend](src/fpmeasure/connectors).
3. Inspect the [metric calculations](src/fpmeasure/metrics.py) and [customer dashboard](app/src).

The Python package still uses the original name fpmeasure. See the [API documentation](https://installtally.com/docs/api/) and [measurement limits](https://installtally.com/docs/measurement/).

## Local development

Use Python 3.13, uv and Node.js 24. From the repository root run

```sh
UV_PYTHON=3.13 uv sync --frozen
uv run python -m pytest -q
node --test tests/*.test.mjs
(cd website && npm ci && npm run check && npm run build && npm test)
(cd app && export ORIGIN=http://127.0.0.1:4176 && npm ci && npm run check && npm run build && npm test)
```

Preview the public site with `cd website && npm run dev`. The app tests launch a temporary backend with synthetic accounts. They exercise login and rate limits and can take several minutes. No production credentials are needed. The optional container test requires a locally built image named by FPMEASURE_CONTAINER_IMAGE.

## Contributing

Open a pull request against main with a regression test. Use synthetic data only. Report vulnerabilities privately to hello@installtally.com. Never attach credentials, customer exports or production logs to issues.

The production monitor is separate from CI. It uses repository secrets MONITOR_LINK and MONITOR_TOKEN for a test campaign. Leave it disabled on forks.

## License

InstallTally is licensed under [AGPL-3.0-only](LICENSE). The [Flutter SDK](packages/fpmeasure_flutter/LICENSE) and [AI plugin](packages/installtally-ai-plugin/LICENSE) are available under Apache-2.0. Third-party components and brand assets retain their own terms, including the [Google sign-in assets](app/static/google-sign-in-asset.txt). The license does not grant trademark rights.
