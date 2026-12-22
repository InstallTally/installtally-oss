import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

const GOOGLE = 'https://accounts.google.com';
/** @param {import('@sveltejs/kit').RequestEvent} event */
async function owner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can manage the Google Analytics connection.');
  if (!event.locals.me?.capabilities?.google_analytics_connections) error(404, 'Google Analytics connections are not enabled on this service.');
  return workspace;
}
const notices = /** @type {Record<string,string>} */ ({
  saved: 'Connected. The first import is running. Reload this page in a minute to see the result.',
  disconnected: 'Disconnected. Imported first opens stay in your reports.'
});
const problems = /** @type {Record<string,string>} */ ({
  cancelled: 'Nothing was connected because access was not allowed at Google.',
  failed: 'Google did not complete the connection. Try again in a few minutes.',
  no_properties: 'This Google account cannot open any Google Analytics property. Continue with another account.',
  expired: 'This connection attempt expired. Continue with Google again.'
});
/** @param {FormData} form */
function revision(form) {
  const value = textField(form, 'expected_revision');
  if (!/^[0-9]{1,9}$/.test(value)) throw new BackendError(400, 'Reload the connection before trying again.');
  return Number(value);
}
/** One uploaded key, or null to use the account that reads Google Play. @param {FormData} form */
async function key(form) {
  const file = form.get('credentials');
  if (!(file instanceof File) || file.size === 0) return null;
  if (form.getAll('credentials').length !== 1 || file.size > 65536) throw new BackendError(400, 'Choose one Google service-account JSON file, up to 64 KiB.');
  try { return JSON.parse(await file.text()); } catch { throw new BackendError(400, 'The selected file is not valid JSON.'); }
}
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await owner(event), productId = event.params.product ?? '', shown = event.url.searchParams.get('notice') ?? '';
  let product, connection;
  try {
    [product, connection] = await Promise.all([
      api.product(event, workspace.id, productId), api.analyticsConnection(event, workspace.id, productId)
    ]);
  } catch (failure) { pageFailure(event, failure); }
  if (!product.config.android_package) error(400, 'This app needs an Android package before connecting Google Analytics.');
  event.locals.providerLogin = connection.google_login ? GOOGLE : null;
  const request = event.url.searchParams.get('choose');
  let choice = null;
  if (request && connection.google_login) {
    try { choice = { request, properties: (await api.analyticsLoginProperties(event, workspace.id, productId, request)).properties }; }
    catch (failure) {
      if (failure instanceof BackendError && failure.status === 400) redirect(303, event.url.pathname + '?notice=expired');
      pageFailure(event, failure);
    }
  }
  return { workspace, product, connection, choice, today: new Date().toISOString().slice(0, 10),
    notice: Object.hasOwn(notices, shown) ? notices[shown] : null, problem: Object.hasOwn(problems, shown) ? problems[shown] : null };
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  login: async (event) => {
    const workspace = await owner(event); await formData(event);
    let url;
    try { url = new URL((await api.startAnalyticsLogin(event, workspace.id, event.params.product ?? '')).url); }
    catch (failure) { return actionFailure(event, failure); }
    if (url.origin !== GOOGLE) error(502, 'The service returned an unexpected sign-in address.');
    redirect(303, url.href, { external: [GOOGLE] });
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  choose: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try {
      await api.chooseAnalyticsProperty(event, workspace.id, event.params.product ?? '', event.url.searchParams.get('choose') ?? '', {
        property_id: textField(form, 'property_id'), expected_revision: revision(form)
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=saved');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  save: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try {
      await api.saveAnalyticsConnection(event, workspace.id, event.params.product ?? '', {
        property_id: textField(form, 'property_id').trim(), credentials: await key(form), expected_revision: revision(form)
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=saved');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  disconnect: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try { await api.disconnectAnalytics(event, workspace.id, event.params.product ?? '', revision(form)); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=disconnected');
  }
};
