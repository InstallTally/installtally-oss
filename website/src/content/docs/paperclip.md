---
title: "Find your InstallTally API key and product UUID for Paperclip"
description: "Find the app ID, create a workspace API key with the right permissions, and connect selected Paperclip agents to InstallTally."
section: docs
order: 6
---

The self-hosted InstallTally plugin for Paperclip asks for two values. The **product UUID** selects the app your agents will work with. The **API key** gives Paperclip access to the workspace that contains that app.

## Which connection do I have?

If Paperclip asks for a product UUID, follow the steps below. This plugin uses the REST API.

The [proposed Paperclip catalog entry](https://github.com/paperclipai/paperclip/pull/26613) uses MCP. It is still in review. On deployments that support it, choose **Sign in with InstallTally** or **Use a workspace API key**. The second option takes only the key. Paste it without the `Bearer` prefix. Ask the agent to list the apps and confirm the intended app before creating a link.

For private sign-in, your browser must be able to return to Paperclip. Check the exact host and port shown during consent. Cancel if you do not recognize them. [Read about private MCP connections](/docs/mcp/).

## Create a key for “Your InstallTally key”

1. [Sign in to InstallTally](https://app.installtally.com/login) and open the workspace that contains your app.
2. Select **API keys** on the workspace page. Only a workspace owner sees this button. If you are viewing an app, select its workspace in the breadcrumb first.
3. Under **Create a key**, enter a name you will recognize, such as `Paperclip reports`.
4. Choose **Read only** for reports and existing links. Choose **Read and change data** if agents also need to create campaign links.
5. Select **Create key**. Copy the full key into **Your InstallTally key** in Paperclip. Save it in a password manager before leaving the page. InstallTally shows it only once.

A key covers **every app in its workspace**. Use a dedicated key for Paperclip. Keep it out of agent chats, task descriptions and campaign URLs. If you lose it, revoke it on the **API keys** page and create a replacement.

## Find the product UUID

Open the app in the same workspace. In the browser address bar, copy the part immediately after `/products/`. Stop at the next slash or question mark.

For example, if the address ends with `/products/456ec6d6-17e5-4e16-a4cf-e62e1e6b4389/links`, paste only `456ec6d6-17e5-4e16-a4cf-e62e1e6b4389` into **InstallTally product UUID**. The earlier value after `/workspaces/` identifies the workspace.

## Choose agents and check access

In Paperclip, open **Plugins**, search for **InstallTally** and select **Connect**. If the plugin is missing, ask your Paperclip administrator to install it on your instance.

Fill in both fields. Review who will have access before connecting. If the form says all agents, select **Change** to choose individual agents.

Start with a read-only request such as “List the campaign links for this app and flag test links.” For a new campaign, ask for a test link first. Test links exclude live store data. [Learn how to interpret campaign reports](/docs/measurement/).
