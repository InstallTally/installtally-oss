import { redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';
import { campaignStatus } from '#lib/server/setup-status.js';
import { observeAi, observeApps, observeStores, observeSetupAutomation } from '#lib/server/setup-observations.js';
import { isConnected } from '#lib/connections.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  const productId = event.params.product ?? '';
  /** @type {{since?:string,until?:string}} */ const dates = {};
  for (const key of /** @type {const} */ (['since', 'until'])) {
    const value = event.url.searchParams.get(key);
    if (value) dates[key] = value;
  }
  try {
    const [product, report, links, labels, stores] = await Promise.all([api.product(event, workspace.id, productId), api.report(event, workspace.id, productId, dates), api.links(event, workspace.id, productId), api.linkLabels(event, workspace.id, productId), api.storeSources(event, workspace.id, productId, event.url.searchParams.get('store_offset') ?? '0')]);
    /** @type {Array<{day:string,source:string,imported_at:string}>} */ const rows = report.aggregate_outcomes;
    const [ai, providers, automation, apps] = await Promise.all([observeAi(event, workspace.id, workspace.role), observeStores(event, workspace, product, stores), observeSetupAutomation(event, workspace, product.id), observeApps(event)]);
    const connections = apps?.find(item => item.id === workspace.id)?.products.find((/** @type {any} */ item) => item.id === product.id)?.connections ?? null;
    const campaign = campaignStatus(product.config, links);
    if (workspace.role === 'viewer' && campaign.state !== 'link_ready') campaign.detail += ' Ask your workspace owner to complete this step.';
    const setup = [
      { id: 'app', title: 'App', state: 'complete', label: 'App registered', detail: `${product.name} is saved in ${workspace.name}. Store report permissions are configured separately.` },
      { id: 'ai', title: 'AI access', ...ai, href: ai.state === 'authorized' ? '/connections' : `/?workspace=${workspace.id}#agent-setup-title`, action: ai.state === 'authorized' ? 'Review AI access' : 'Connect or resume AI setup' },
      { id: 'campaign', title: 'Campaign links', ...campaign, href: '#links', action: workspace.role === 'viewer' || campaign.state === 'link_ready' ? 'View campaign setup' : 'Continue campaign setup' },
      ...automation, ...providers
    ];
    // Finished setup steps step aside; they open again when something still has to be done.
    const setupOpen = event.url.searchParams.has('setup') || !connections || !isConnected(connections) || connections.some((/** @type {any} */ item) => item.state === 'attention')
      || ['missing_link', 'needs_apple_token'].includes(campaign.state) || automation.length > 0;
    return {
      workspace, product, report, links, labels, dates, stores, setup, connections, setupOpen,
      canConnectPlay: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.google_play_connections) && Boolean(product.config.android_package),
      canConnectAnalytics: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.google_analytics_connections) && Boolean(product.config.android_package),
      canConnectSales: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.google_play_sales) && Boolean(product.config.android_package),
      analytics: (connections ?? []).some((/** @type {any} */ item) => item.provider === 'google_analytics'),
      canConnectRevenueCat: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.revenuecat_connections) && Boolean(product.config.android_package || product.config.ios_app_id),
      revenuecat: (connections ?? []).some((/** @type {any} */ item) => item.provider === 'revenuecat'),
      metaAds: Boolean(event.locals.me?.capabilities?.meta_ads_connections),
      canConnectApple: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.app_store_connections) && Boolean(product.config.ios_app_id),
      sources: [...new Set(rows.map(row => row.source))],
      dataThrough: rows.map(row => row.day).sort().at(-1) ?? null,
      importedAt: rows.map(row => row.imported_at).sort().at(-1) ?? null,
      notice: ({ provider: 'Apple campaign token saved.', imported: 'Report imported.', archived: 'Campaign link archived.' })[/** @type {'provider'|'imported'|'archived'} */ (event.url.searchParams.get('notice'))] ?? null
    };
  } catch (failure) { pageFailure(event, failure); }
}
/** @param {import('@sveltejs/kit').RequestEvent} event */
async function context(event) {
  const form = await formData(event);
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  return { form, workspace, product: event.params.product ?? '' };
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  setAppleProviderToken: async (event) => {
    const { form, workspace, product } = await context(event);
    try { await api.setAppleProviderToken(event, workspace.id, product, textField(form, 'apple_provider_token')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, `${event.url.pathname}?notice=provider#links`);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  createLink: async (event) => {
    const { form, workspace, product } = await context(event);
    let link;
    try {
      link = await api.createLink(event, workspace.id, product, {
        name: textField(form, 'name'), channel: textField(form, 'channel'), country: textField(form, 'country'), ad: textField(form, 'ad'), test_mode: form.get('test_mode') === 'on'
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, `${event.url.pathname}/links/${link.id}?notice=created`);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  importReport: async (event) => {
    const { form, workspace, product } = await context(event);
    try {
      let rows;
      try { rows = JSON.parse(textField(form, 'rows')); } catch { throw new BackendError(400, 'Paste a valid JSON array of aggregate rows.'); }
      if (!Array.isArray(rows)) throw new BackendError(400, 'The report must be a JSON array of rows.');
      await api.importReport(event, workspace.id, product, textField(form, 'kind'), { source: textField(form, 'source'), rows });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, `${event.url.pathname}?notice=imported`);
  }
};
