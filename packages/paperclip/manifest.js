import { tools } from "./connector.js";

const description = "Create campaign links and measure app installs, spend, revenue and ROAS.";
export default {
  id: "installtally", apiVersion: 1, version: "0.1.0", displayName: "InstallTally",
  author: "InstallTally", description, categories: ["connector"],
  capabilities: ["connectors.provide"], entrypoints: { worker: "worker.js" },
  apps: [{
    schemaVersion: 1, slug: "acquisition", name: "InstallTally", description,
    categories: ["analytics"], branding: { logoUrl: "https://installtally.com/favicon.svg" },
    urlPatterns: ["https://app.installtally.com/*"], docsUrl: "https://installtally.com/docs/api/",
    methods: [{
      key: "workspace", transport: "plugin", auth: "api_key", ownershipModes: ["customer"],
      riskTier: "S2", whenToUse: description,
      credentialFields: [{
        key: "apiKey", label: "InstallTally workspace API key", type: "password",
        placeholder: "Paste workspace key", required: true, secret: true
      }],
      consoleLinks: { keys: "https://installtally.com/docs/paperclip/", docs: "https://installtally.com/docs/api/" },
      guidanceMd: "Use a workspace API key and the product UUID from InstallTally. Read-only keys support reports. Creating links requires write access. Check integration and existing links first. Test links exclude live provider data.",
      settingsSchema: { type: "object", properties: {
        productId: { type: "string", title: "InstallTally product UUID" }
      }, required: ["productId"], additionalProperties: false },
      tools: { kind: "static", list: tools }
    }]
  }]
};
