import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

/** @param {import('@sveltejs/kit').RequestEvent} event */
async function owner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can manage Google Play sales.');
  if (!event.locals.me?.capabilities?.google_play_sales) error(404, 'Google Play sales are not enabled on this service.');
  return workspace;
}
const notices = /** @type {Record<string,string>} */ ({
  on: 'Sales are on. The first import is running. Reload this page in a minute to see the result.',
  off: 'Sales are off. The imported sales are deleted.'
});
/** @param {FormData} form */
function revision(form) {
  const value = textField(form, 'expected_revision');
  if (!/^[0-9]{1,9}$/.test(value)) throw new BackendError(400, 'Reload the page before trying again.');
  return Number(value);
}
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await owner(event), productId = event.params.product ?? '', shown = event.url.searchParams.get('notice') ?? '';
  let product, sales;
  try {
    [product, sales] = await Promise.all([api.product(event, workspace.id, productId), api.playSales(event, workspace.id, productId)]);
  } catch (failure) { pageFailure(event, failure); }
  if (!product.config.android_package) error(400, 'This app needs an Android package before importing Google Play sales.');
  return { workspace, product, sales, today: new Date().toISOString().slice(0, 10), notice: Object.hasOwn(notices, shown) ? notices[shown] : null };
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  turnOn: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try { await api.turnOnPlaySales(event, workspace.id, event.params.product ?? '', revision(form)); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=on');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  turnOff: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try { await api.turnOffPlaySales(event, workspace.id, event.params.product ?? '', revision(form)); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=off');
  }
};
