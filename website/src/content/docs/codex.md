---
title: Connect Codex
description: Connect Codex to your InstallTally workspace and use aggregate measurement without adding an SDK to your app.
section: docs
order: 3
---

## Private setup through MCP

InstallTally plugin 0.1.9 uses the existing authorized owner MCP connection and a local private MCP companion. It never opens a browser, customer panel, provider console or login URL. The companion reads only an explicitly selected local reader file and transfers it directly over TLS; raw credentials and plaintext upload capabilities stay outside model context and MCP arguments/results. [Source and workflow](https://github.com/InstallTally/installtally-ai-plugins).

The hosted service supports private MCP setup. Verify your connection exposes `begin_provider_setup`, `prepare_provider_handoff` and `advance_provider_setup`. Missing tools or provider authority are explicit blockers, with no browser fallback. First-time identity/consent, Apple API-key creation, Google managed-reader provisioning and automatic discovery of every Play report bucket are not supplied by this workflow. Existing authorized credentials and a verified Google bucket are prerequisites. Report readers are stored encrypted on the server. With explicit durable owner consent, `set_provider_setup_background` continues pending report discovery and source binding after the client closes, including delayed Apple reports. The owner can read progress in the app or `get_provider_setup.background_setup`. Pending setup and existing source imports have separate pause/disconnect controls; ending an MCP session does not disconnect the store integration. A saved source does not prove an imported report.

The plugin checks its own version against the latest public stable release once per setup/doctor invocation. It offers an update only for a newer release. Offline/unknown checks continue without claiming current; doctor never updates. A one-time update and new session are required to gain the new workflow.



For guided setup, install the official InstallTally plugin with its skills and reuse your existing authorized workspace MCP. Missing first-time identity/consent is a separate prerequisite; the agent does not initiate a login flow. Not yet verified: connecting a store this way with an outside customer's account.

## Install the setup skills

```sh
codex plugin marketplace add InstallTally/installtally-ai-plugins
codex plugin add installtally@installtally
```

Use plugin 0.1.9 or later and start a new session after installing/updating. Ask Codex to load the `setup` skill from the InstallTally plugin for this app. Setup preserves your explicit or previous platform selection; otherwise it detects verified store IDs and starts both available platforms or the single verified platform without a platform question. Ambiguous app/workspace matches, conflicting IDs or missing reliable evidence need clarification. It must immediately load `setup-app-store-reports` for selected iOS and `setup-google-play-reports` for selected Android. If a required skill is missing, update the plugin; a plain MCP connection does not install the skills. The [public plugin README](https://github.com/InstallTally/installtally-ai-plugins) includes update commands.

Reuse the existing authorized owner connection; MCP-only setup never starts a browser login. Missing first-time authorization is a separate prerequisite. Let the agent verify authenticated access with `list_products`. A saved connection is not proof that the skills were loaded or store reports were imported.

## Advanced: provisioned remote HTTP connection

Existing operator-provisioned connections can use the endpoint below with a private bearer. These data tools do not install the provider skills. Configure `bearer_token_env_var` to reference a private environment variable, such as `FPMEASURE_TOKEN`.

```toml
[mcp_servers.fpmeasure]
url = "@@MCP_URL@@"
bearer_token_env_var = "FPMEASURE_TOKEN"
```

Set the environment variable using your local secret mechanism before starting Codex. The example deliberately contains no credential. Do not put the token directly into project configuration.

## Confirm the connection

Use Codex's MCP connection controls or `codex mcp list`, then ask it to call `list_products`. A configuration entry alone is not proof that authentication or tool discovery succeeded.

## Start from your app repository

> Connect this app to InstallTally in aggregate mode. Read its real store IDs from the repository, reuse an existing product if present, and create a test campaign link. Do not install an attribution SDK. Tell me which provider reports are still required.

## Local bridge

Existing operator-installed connections may launch `fpmeasure-mcp --config` with a private local file. The bridge can expose explicitly configured local report snapshots that remote HTTP cannot read. There is not yet a verified public package-install flow; do not install an unverified similarly named package.

The current credential can manage every product in its workspace. [Review its scope](/docs/security/) before sharing it with an agent.

Client features may vary by version. See [OpenAI's MCP documentation](https://developers.openai.com/codex/mcp/) for current client configuration.

Missing store readers automatically invoke `prepare-store-access` before requesting finished credential files. Version 0.1.9 exposes the version preflight and scoped Google service-account metadata discovery through local MCP, so these checks work without shell access. Key creation/transfer still requires the specific owner authorization; unavailable Apple keys, Play permissions and report bucket remain explicit prerequisites.
