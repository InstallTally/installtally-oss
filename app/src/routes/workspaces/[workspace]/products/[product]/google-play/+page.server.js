import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

/** @param {import('@sveltejs/kit').RequestEvent} event */
async function owner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can manage Google Play credentials.');
  if (!event.locals.me?.capabilities?.google_play_connections) error(404, 'Customer Google Play connections are not enabled on this service.');
  return workspace;
}
/** @param {FormData} form */
function revision(form) {
  const value = textField(form, 'expected_revision');
  if (!/^[0-9]{1,9}$/.test(value)) throw new BackendError(400, 'Reload the connection before trying again.');
  return Number(value);
}
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await owner(event), productId = event.params.product ?? '';
  const sourceId = event.url.searchParams.get('source');
  try {
    const product = await api.product(event, workspace.id, productId);
    if (!product.config.android_package) error(400, 'This product needs an Android package before connecting Google Play.');
    const connection = sourceId ? await api.playConnection(event, workspace.id, productId, sourceId) : null;
    return { workspace, product, connection, sourceId,
      notice: ({ saved: 'Credentials saved. Google access is checked when a report is fetched.', disconnected: 'Disconnected. Saved reports remain available.' })[/** @type {'saved'|'disconnected'} */(event.url.searchParams.get('notice'))] ?? null };
  } catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  save: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    const source = textField(form, 'source_id');
    try {
      const file = form.get('credentials');
      if (form.getAll('credentials').length !== 1 || !(file instanceof File) || file.size === 0 || file.size > 65536) throw new BackendError(400, 'Choose one Google service-account JSON file, up to 64 KiB.');
      let credentials;
      try { credentials = JSON.parse(await file.text()); } catch { throw new BackendError(400, 'The selected file is not valid JSON.'); }
      const months = textField(form, 'months_back');
      if (!/^[0-9]{1,2}$/.test(months)) throw new BackendError(400, 'Choose 1–24 recent months.');
      await api.savePlayConnection(event, workspace.id, event.params.product ?? '', source, {
        credentials, bucket: textField(form, 'bucket') || null, expected_revision: revision(form),
        months_back: Number(months), breakdowns: form.getAll('breakdown'),
        acknowledge_account_wide_access: form.get('acknowledge_account_wide_access') === 'on'
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?' + new URLSearchParams({ source, notice: 'saved' }));
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  disconnect: async (event) => {
    const workspace = await owner(event), form = await formData(event);
    const source = textField(form, 'source_id');
    try { await api.disconnectPlay(event, workspace.id, event.params.product ?? '', source, revision(form)); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?' + new URLSearchParams({ source, notice: 'disconnected' }));
  }
};
