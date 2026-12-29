# InstallTally for Paperclip

This plugin adds an Analytics entry to Plugins. It uses the InstallTally REST API and a Paperclip-managed credential per connection. Tested with Paperclip 2026.1214.0 and Node 24.

## Reporting skill

Import [installtally-report](skills/installtally-report/SKILL.md) as a company skill and assign it to authorized reporting agents. The skill explains how to read delayed store reports, GA4 coverage and revenue. Installing the plugin alone does not assign skills or grant company access.

## Install on a self-hosted instance

1. Run `npm ci` and `npm test` in this directory. Keep the directory on the Paperclip host.
2. In instance plugin settings, install the absolute path as a local plugin. Check that the plugin is ready.
3. In the target company, open Plugins, search for InstallTally under All and choose Connect.
4. Follow [the public setup guide](https://installtally.com/docs/paperclip/) for the product UUID and workspace API key. Choose the agents that should have access. Installing the plugin makes the catalog entry available across the instance. Each company needs its own connection.
5. Start with `get_integration` and `list_links`. Check the expected product before enabling writes.

## Agent tools

- `create_link` requires name, channel, uppercase country code, ad and an explicit test_mode boolean. Use a write key and Ask first for this tool. Identical active campaigns reuse the same link.
- `get_report` takes inclusive since and until dates in YYYY-MM-DD format. Optional link_id limits results to one campaign. Set test_mode to true only for QA. Store imports are excluded from test reports.
- Production report rows can include `campaign_sha256` for aggregate matching. Compare it with the lowercase hexadecimal SHA-256 digest of the complete public campaign label in UTF-8, without normalization. Require one exact match in the same product and reporting window. Keep shared links grouped. Missing or ambiguous matches remain unknown. The digest does not prove a first install, a purchase or a causal link.

Keep revenue, currency, reporting periods and lower bounds together. A missing count is unknown. A connection targets one product, but the key itself covers the workspace. Revoke compromised keys in InstallTally and replace them in Paperclip.
