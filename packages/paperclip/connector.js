import { z } from "zod";
import { createHash } from "node:crypto";

const label = z.string().trim().min(1).max(200);
const schemas = {
  list_links: z.strictObject({}),
  get_integration: z.strictObject({}),
  create_link: z.strictObject({
    name: label, channel: label, country: z.string().regex(/^[A-Z]{2}$/),
    ad: label, test_mode: z.boolean()
  }),
  get_report: z.strictObject({
    since: z.iso.date(), until: z.iso.date(), test_mode: z.boolean().optional(),
    link_id: label.optional()
  })
};

const descriptions = {
  list_links: "List campaign URLs and IDs. Check archived and test_mode before reuse.",
  get_integration: "Check measurement capabilities and setup gaps for the connected app.",
  create_link: "Create or reuse a shared campaign URL. Use test_mode=true for QA. Use false only for an authorized live campaign. Country is a two-letter uppercase code.",
  get_report: "Read installs, spend, CPI, revenue and ROAS for inclusive dates. Optionally select one link_id. Null means unknown. Respect source dates, lower bounds and currencies. Never assign overall revenue to a campaign."
};

export const tools = Object.entries(schemas).map(([name, schema]) => ({
  name, description: descriptions[name], risk: name === "create_link" ? "write" : "read",
  parametersSchema: z.toJSONSchema(schema, { target: "draft-7" })
}));

export async function call(name, args, connection, request = fetch) {
  const product = z.uuid().parse(connection?.settings?.productId);
  const credential = connection?.credential;
  if (credential?.kind !== "api_key" || !credential.value) throw Error("Missing InstallTally key");
  const input = schemas[name].parse(args);
  const write = name === "create_link";
  let path = name === "get_integration" ? "integration" : "links";
  if (name === "get_report") {
    const { since, until, test_mode = false } = input;
    if (since > until) throw Error("Invalid date range");
    path = "report?" + new URLSearchParams({ since, until, test_mode });
  }
  const response = await request(`https://api.installtally.com/v1/products/${product}/${path}`, {
    method: write ? "POST" : "GET",
    headers: { Authorization: "Bearer " + credential.value, "Content-Type": "application/json" },
    body: write ? JSON.stringify(input) : undefined,
    redirect: "error", signal: AbortSignal.timeout(20000)
  });
  if (!response.ok) throw Error("InstallTally HTTP " + response.status);
  let data = await response.json();
  if (name === "get_report") {
    const { link_results, overall_economics, store_results, product_id, product_name,
      since, until, date_basis, generated_at, test_mode, measurement_mode, limitations } = data;
    const context = { product_id, product_name, since, until, date_basis, generated_at,
      test_mode, measurement_mode, limitations };
    // Match aggregate chart labels even when the host masks fields named "token".
    for (const row of link_results) {
      delete row.campaign_sha256;
      const campaign = row.campaign_token;
      if (product_id === product && test_mode === false && !input.test_mode &&
          typeof campaign === "string" && /^fp_[a-f0-9]{24}$/.test(campaign)) {
        row.campaign_sha256 = createHash("sha256").update(campaign).digest("hex");
      }
    }
    if (input.link_id) {
      const row = link_results.find(item => item.link_id === input.link_id);
      if (!row) throw Error("Link unavailable for this app and mode");
      data = { ...context, link_results: [row] };
    } else {
      data = { ...context, link_results, overall_economics, store_results,
        totals: data.totals, measurement_status: data.measurement_status };
    }
  }
  return { content: JSON.stringify(data), data };
}
