import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

const META = 'https://www.facebook.com', META_HOSTS = 'https://*.facebook.com'; // the sign-in moves between Meta's hosts
/** @param {import('@sveltejs/kit').RequestEvent} event */
async function owner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can manage the Meta Ads connection.');
  if (!event.locals.me?.capabilities?.meta_ads_connections) error(404, 'Meta Ads connections are not enabled on this service.');
  return workspace;
}
const notices = {
  saved: 'Connected. The first import is running. Reload this page in a minute to see the result.',
  disconnected: 'Disconnected. Imported spend stays in your reports.'
};
const problems = {
  cancelled: 'Nothing was connected because the sign-in at Meta was not finished.',
  failed: 'Meta did not complete the connection. Try again in a few minutes.',
  no_accounts: 'Meta returned no ad accounts. Connect again and select at least one ad account.',
  expired: 'This connection attempt expired. Connect with Facebook again.'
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
  const request = event.url.searchParams.get('choose'), shown = event.url.searchParams.get('notice') ?? '';
  let product, connection;
  try {
    [product, connection] = await Promise.all([
      api.product(event, workspace.id, productId), api.metaConnection(event, workspace.id, productId)
    ]);
  } catch (failure) { pageFailure(event, failure); }
  event.locals.providerLogin = connection.facebook_login ? META_HOSTS : null;
  let choice = null;
  if (request && connection.facebook_login) {
    try { choice = { request, accounts: (await api.metaLoginAccounts(event, workspace.id, productId, request)).accounts }; }
    catch (failure) {
      if (failure instanceof BackendError && failure.status === 400) redirect(303, event.url.pathname + '?notice=expired');
      pageFailure(event, failure);
    }
  }
  return { workspace, product, connection, choice,
    notice: Object.hasOwn(notices, shown) ? notices[/** @type {keyof typeof notices} */(shown)] : null,
    problem: Object.hasOwn(problems, shown) ? problems[/** @type {keyof typeof problems} */(shown)] : null };
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  login: async (event) => {
    const workspace = await owner(event); await formData(event);
    let url;
    try { url = new URL((await api.startMetaLogin(event, workspace.id, event.params.product ?? '')).url); }
    catch (failure) { return actionFailure(event, failure); }
    if (url.origin !== META) error(502, 'The service returned an unexpected sign-in address.');
    redirect(303, url.href, { external: [META] });
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  choose: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try {
      await api.chooseMetaAccount(event, workspace.id, event.params.product ?? '', textField(form, 'request'), {
        ad_account_id: textField(form, 'ad_account_id'), expected_revision: revision(form)
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=saved');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  save: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try {
      await api.saveMetaConnection(event, workspace.id, event.params.product ?? '', {
        ad_account_id: textField(form, 'ad_account_id').replace(/^act_/, ''),
        access_token: textField(form, 'access_token'),
        expected_revision: revision(form),
        acknowledge_read_access: form.get('acknowledge_read_access') === 'on'
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=saved');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  disconnect: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    try { await api.disconnectMeta(event, workspace.id, event.params.product ?? '', revision(form)); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=disconnected');
  }
};
