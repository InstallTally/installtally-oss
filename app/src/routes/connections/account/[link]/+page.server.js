import { fail, redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { requireUser, formData, actionFailure, pageFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const me = await requireUser(event);
  try { return { offer: await api.accountLink(event, event.params.link ?? ''), email: me.contact.email }; }
  catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  default: async (event) => {
    const form = await formData(event);
    const kept = { chosen: form.getAll('workspace_id').map(String), grants: form.getAll('grant_id').map(String) };
    if (kept.chosen.length === 0) return fail(400, { ...kept, message: 'Select at least one workspace.' });
    try { await api.shareWorkspaces(event, event.params.link ?? '', { workspace_ids: kept.chosen, grant_ids: kept.grants }); }
    catch (failure) {
      const refused = actionFailure(event, failure);
      return fail(refused.status, { ...kept, ...refused.data });
    }
    redirect(303, '/connections?account=added');
  }
};
