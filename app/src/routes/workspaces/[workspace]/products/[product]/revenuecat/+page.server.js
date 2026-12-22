import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

/** @param {import('@sveltejs/kit').RequestEvent} event */
async function owner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can manage the RevenueCat connection.');
  if (!event.locals.me?.capabilities?.revenuecat_connections) error(404, 'RevenueCat connections are not enabled on this service.');
  return workspace;
}
const notices = {
  saved: 'Connected. The first import is running. Reload this page in a minute to see the result.',
  disconnected: 'Disconnected. Imported proceeds stay in your reports.'
};
/** @param {FormData} form */
function revision(form) {
  const value = textField(form, 'expected_revision');
  if (!/^[0-9]{1,9}$/.test(value)) throw new BackendError(400, 'Reload the connection before trying again.');
  return Number(value);
}
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await owner(event), productId = event.params.product ?? '';
  const shown = event.url.searchParams.get('notice') ?? '';
  try {
    const [product, connection] = await Promise.all([
      api.product(event, workspace.id, productId), api.revenuecatConnection(event, workspace.id, productId)
    ]);
    return { workspace, product, connection,
      notice: Object.hasOwn(notices, shown) ? notices[/** @type {keyof typeof notices} */(shown)] : null };
  } catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  save: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try {
      await api.saveRevenueCatConnection(event, workspace.id, event.params.product ?? '', {
        project_id: textField(form, 'project_id'),
        api_key: textField(form, 'api_key'),
        include_ios: form.get('include_ios') === 'on',
        expected_revision: revision(form),
        acknowledge_read_access: form.get('acknowledge_read_access') === 'on'
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=saved');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  disconnect: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try { await api.disconnectRevenueCat(event, workspace.id, event.params.product ?? '', revision(form)); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=disconnected');
  }
};
