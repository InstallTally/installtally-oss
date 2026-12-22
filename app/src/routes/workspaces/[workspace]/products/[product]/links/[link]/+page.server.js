import { error, redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

const notices = /** @type {Record<string,string>} */ ({ created: 'Campaign link created. Use the address below in your ad.', renamed: 'Name saved.' });

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? ''), productId = event.params.product ?? '';
  let product, report, links, labels;
  try {
    [product, report, links, labels] = await Promise.all([
      api.product(event, workspace.id, productId), api.report(event, workspace.id, productId, {}),
      api.links(event, workspace.id, productId), api.linkLabels(event, workspace.id, productId)
    ]);
  } catch (failure) { pageFailure(event, failure); }
  const link = links.find((/** @type {any} */ item) => item.id === event.params.link);
  if (!link) error(404, 'This campaign link does not exist in this app.');
  const shown = event.url.searchParams.get('notice') ?? '';
  return {
    workspace, product, link, label: labels[link.id] ?? '', today: report.generated_at.slice(0, 10),
    result: (report.link_results ?? []).find((/** @type {any} */ item) => item.link_id === link.id) ?? null,
    spendRows: link.test_mode ? [] : report.spend_rows.filter((/** @type {any} */ row) => row.campaign === link.campaign_token || row.campaign === link.name),
    notice: Object.hasOwn(notices, shown) ? notices[shown] : null
  };
}
/** @param {import('@sveltejs/kit').RequestEvent} event */
async function context(event) {
  const form = await formData(event);
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  return { form, workspace, product: event.params.product ?? '', link: event.params.link ?? '' };
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  rename: async (event) => {
    const { form, workspace, product, link } = await context(event);
    try { await api.labelLink(event, workspace.id, product, link, textField(form, 'label')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, `${event.url.pathname}?notice=renamed`);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  archive: async (event) => {
    const { workspace, product, link } = await context(event);
    try { await api.archiveLink(event, workspace.id, product, link); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, `/workspaces/${workspace.id}/products/${product}?notice=archived#links`);
  }
};
