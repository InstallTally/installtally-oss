---
title: Connect Claude
description: Use Claude Code with InstallTally's authenticated MCP tools and understand the current limits of remote Claude connectors.
section: docs
order: 4
---

## Private setup through MCP

InstallTally plugin 0.1.9 uses the existing authorized owner MCP connection and a local private MCP companion. It never opens a browser, customer panel, provider console or login URL. The companion reads only an explicitly selected local reader file and transfers it directly over TLS; raw credentials and plaintext upload capabilities stay outside model context and MCP arguments/results. [Source and workflow](https://github.com/InstallTally/installtally-ai-plugins).

The hosted service supports private MCP setup. Verify your connection exposes `begin_provider_setup`, `prepare_provider_handoff` and `advance_provider_setup`. Missing tools or provider authority are explicit blockers, with no browser fallback. First-time identity/consent, Apple API-key creation, Google managed-reader provisioning and automatic discovery of every Play report bucket are not supplied by this workflow. Existing authorized credentials and a verified Google bucket are prerequisites. Report readers are stored encrypted on the server. With explicit durable owner consent, `set_provider_setup_background` continues pending report discovery and source binding after the client closes, including delayed Apple reports. The owner can read progress in the app or `get_provider_setup.background_setup`. Pending setup and existing source imports have separate pause/disconnect controls; ending an MCP session does not disconnect the store integration. A saved source does not prove an imported report.

The plugin checks its own version against the latest public stable release once per setup/doctor invocation. It offers an update only for a newer release. Offline/unknown checks continue without claiming current; doctor never updates. A one-time update and new session are required to gain the new workflow.



For guided setup, install the official InstallTally plugin with its skills and reuse the existing authorized workspace MCP. The workflow never starts a browser login. Not yet verified: connecting a store this way with an outside customer's account.

## Claude Code

```sh
claude plugin marketplace add InstallTally/installtally-ai-plugins
claude plugin install installtally@installtally
```

Use plugin 0.1.9 or later. Start a new session, reuse the existing authorized InstallTally MCP, then run `/installtally:setup` from your app repository. Setup immediately discovers verified store IDs and the matching registered app, preserving your explicit or previous platform selection. Otherwise it configures both available platforms or the single verified platform without a platform confirmation. It asks only for conflicting IDs, ambiguous app/workspace matches or missing reliable platform evidence. Setup must load `setup-app-store-reports` and/or `setup-google-play-reports` for the selected platforms. Missing skills require installing/updating the plugin; do not substitute a generic setup prompt. Use `/installtally:doctor` for read-only checks.

The [public plugin README](https://github.com/InstallTally/installtally-ai-plugins) includes update commands. Existing MCP access alone does not install these skills.

## Advanced: provisioned bearer connection

Existing operator-provisioned connections can use the remote HTTP endpoint below with an Authorization bearer in private client configuration. Keep secrets out of shared `.mcp.json` files, source control and chat transcripts.

If your client version supports environment expansion, the connection shape is:

```json
{
  "mcpServers": {
    "fpmeasure": {
      "type": "http",
      "url": "@@MCP_URL@@",
      "headers": {"Authorization": "Bearer ${FPMEASURE_TOKEN}"}
    }
  }
}
```

Use `/mcp` inside Claude Code to check connection state. Then ask for `list_products`; verify the returned workspace products before making changes.

## Claude Desktop and remote connectors

An existing installed stdio bridge can be used by compatible desktop clients. This does not mean InstallTally is approved in the Claude connectors directory. Directory submission is pending. Not yet verified: signing in from Claude with a new InstallTally account.

## Ask for a source-aware report

> Show the last complete week's acquisition evidence for this product. Keep Apple Ads, App Store and Google Play results separate. Explain missing values, source dates and reporting limitations. Do not change campaigns or budgets.

See [Anthropic's MCP setup guide](https://code.claude.com/docs/en/mcp) for supported configuration in your version and [InstallTally's MCP reference](/docs/mcp/) for the tool contract.

Missing store readers automatically invoke `prepare-store-access` before requesting finished credential files. Version 0.1.9 exposes the version preflight and scoped Google service-account metadata discovery through local MCP, so these checks work without shell access. Key creation/transfer still requires the specific owner authorization; unavailable Apple keys, Play permissions and report bucket remain explicit prerequisites.
