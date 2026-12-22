import { randomUUID } from 'node:crypto';
import { redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  try { return { workspace, keys: await api.apiKeys(event, workspace.id), requestId: randomUUID() }; }
  catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  // No redirect here: this response is the only place where the key is ever shown.
  // request_id stops a double click or a reload of this response from making a second key.
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  create: async (event) => {
    const form = await formData(event); const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    try {
      const { key, name } = await api.createApiKey(event, workspace.id, { name: textField(form, 'name'), access: textField(form, 'access'), request_id: textField(form, 'request_id') });
      return { created: { key, name } };
    } catch (failure) { return actionFailure(event, failure); }
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  revoke: async (event) => {
    const form = await formData(event); const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    try { await api.revokeApiKey(event, workspace.id, textField(form, 'key_id')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname);
  }
};
