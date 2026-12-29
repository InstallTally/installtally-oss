import test from "node:test";
import assert from "node:assert/strict";
import { call } from "./connector.js";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

test("ships report guidance for delayed stores and Apple attribution", () => {
  const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url)));
  assert.ok(pkg.files.includes("skills"));
  const guide = readFileSync(new URL("./skills/installtally-report/SKILL.md", import.meta.url), "utf8");
  for (const field of ["first_opens_after_play", "proceeds_usd", "sales_usd", "ios_postbacks"])
    assert.ok(guide.includes(field), field);
});

const productId = "456ec6d6-17e5-4e16-a4cf-e62e1e6b4389";
const connection = { settings: { productId }, credential: { kind: "api_key", value: "fixture" } };
const link = { name: "Winter", channel: "Meta", country: "PL", ad: "A", test_mode: true };
const dates = { since: "2026-12-01", until: "2026-12-10" };

test("matches public campaign labels to production report rows without hashing other values", async () => {
  const label = "fp_" + "abcd".repeat(6);
  const digest = createHash("sha256").update(label).digest("hex");
  const report = async (args, value = label, overrides = {}) =>
    call("get_report", { ...dates, ...args }, connection, async () => Response.json({
      product_id: productId, test_mode: false, ...overrides,
      link_results: [{ link_id: "A", campaign_token: value }, { link_id: "B" }]
    }));
  const all = await report({});
  assert.equal(all.data.link_results[0].campaign_sha256, digest);
  assert.equal(all.data.link_results[1].campaign_sha256, undefined);
  const single = await report({ link_id: "A" });
  assert.equal(JSON.parse(single.content).link_results[0].campaign_sha256, digest);
  for (const value of [null, "***REDACTED***", "fp_short", label + "0", label + "\n", [label]]) {
    assert.equal((await report({}, value)).data.link_results[0].campaign_sha256, undefined);
  }
  for (const overrides of [{ test_mode: true }, { product_id: "other" }]) {
    assert.equal((await report({}, label, overrides)).data.link_results[0].campaign_sha256, undefined);
  }
  assert.equal((await report({ test_mode: true })).data.link_results[0].campaign_sha256, undefined);
});

test("creates separate QA and live links with the connection credential", async () => {
  for (const test_mode of [true, false]) {
    const input = { ...link, test_mode };
    const result = await call("create_link", input, connection, async (url, options) => {
      assert.equal(url, "https://api.installtally.com/v1/products/" + productId + "/links");
      assert.equal(options.headers.Authorization, "Bearer fixture");
      assert.equal(options.redirect, "error");
      assert.equal(options.method, "POST");
      assert.deepEqual(JSON.parse(options.body), input);
      return Response.json({ url: "https://example.org/r/test", test_mode }, { status: 201 });
    });
    assert.equal(result.data.test_mode, test_mode);
    assert.match(result.content, /example.org/);
  }
});

test("rejects cross-product arguments, missing credentials, ambiguous writes and invalid ranges before HTTP", async () => {
  let calls = 0;
  for (const args of [
    ["list_links", { productId: "other" }, connection],
    ["list_links", {}, {}],
    ["create_link", { ...link, test_mode: undefined }, connection],
    ["get_report", { ...dates, since: "2026-11-31" }, connection],
    ["get_report", { ...dates, until: "2026-11-30" }, connection]
  ]) await assert.rejects(call(...args, async () => { calls++; }));
  assert.equal(calls, 0);
});

test("preserves reported installs, lower bounds and missing campaign revenue", async () => {
  const row = { link_id: "A", economics: { ios: { installs: 7, installs_lower_bound: true, revenue: null } } };
  const result = await call("get_report", { ...dates, link_id: "A" }, connection, async url => {
    assert.ok(url.endsWith("/report?since=2026-12-01&until=2026-12-10&test_mode=false"));
    return Response.json({ link_results: [row, { link_id: "B" }], overall_economics: { revenue: 50 } });
  });
  assert.deepEqual(result.data.link_results, [row]);
  assert.equal(result.data.overall_economics, undefined);
});

test("does not echo API error bodies", async () => {
  await assert.rejects(call("list_links", {}, connection, async () =>
    new Response("private", { status: 403 })), { message: "InstallTally HTTP 403" });
});

test("preserves the GA4 subset and independent store revenue on a full report", async () => {
  const link_results = [{ economics: { android: { first_opens: 17, first_opens_after_play: 4 } } }];
  const store_results = { google_play: { sales: null }, app_store: { revenue: { proceeds_usd: 9 } } };
  const result = await call("get_report", dates, connection, async () =>
    Response.json({ link_results, store_results }));
  assert.deepEqual(result.data.link_results, link_results);
  assert.deepEqual(result.data.store_results, store_results);
});

test("Paperclip can prompt for a masked workspace key and required product", async () => {
  const { pluginManifestV1Schema } = await import("@paperclipai/shared");
  const manifest = pluginManifestV1Schema.parse((await import("./manifest.js")).default);
  const [method] = manifest.apps[0].methods;
  assert.ok(method.credentialFields?.some(field =>
    field.key === "apiKey" && field.secret && field.required && field.type === "password"));
  assert.deepEqual(method.settingsSchema.required, ["productId"]);
  assert.deepEqual(method.tools.list.filter(tool => tool.risk !== "read").map(tool => tool.name), ["create_link"]);
});

test("the API key help link opens the public Paperclip guide", async () => {
  const { default: manifest } = await import("./manifest.js");
  assert.equal(manifest.apps[0].methods[0].consoleLinks.keys, "https://installtally.com/docs/paperclip/");
});
