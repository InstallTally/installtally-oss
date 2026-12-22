import { redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { requireUser, requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  try { return { workspace, you: (await requireUser(event)).account.id, members: await api.members(event, workspace.id) }; }
  catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  setMember: async (event) => {
    const form = await formData(event); const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    try { await api.setMember(event, workspace.id, textField(form, 'account_id'), textField(form, 'role')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  removeMember: async (event) => {
    const form = await formData(event); const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    try { await api.removeMember(event, workspace.id, textField(form, 'account_id')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname);
  }
};
