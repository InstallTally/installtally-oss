import { fail, redirect } from '@sveltejs/kit';
import { accountStep } from '#lib/server/accountStep.js';
import { api, BackendError } from '#lib/server/api.js';
import { goToIdentity, signIns, TOO_MANY } from '#lib/server/identity.js';
import { requireUser, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const { workspaces, contact: { email } } = await requireUser(event);
  const step = accountStep(event.url.searchParams.get('account'), email);
  try { return { enabled: true, step, email, workspaces, grants: await api.grants(event) }; }
  catch (failure) {
    if (failure instanceof BackendError && failure.status === 404) return { enabled: false, step, email, workspaces, grants: [] };
    pageFailure(event, failure);
  }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  otherAccount: async (event) => {
    await formData(event);
    if (!signIns.allow(event.getClientAddress())) return fail(429, { message: TOO_MANY });
    let begun;
    try { begun = await api.startAccountLink(event); }
    catch (failure) { return actionFailure(event, failure); }
    goToIdentity(event, begun, 'link', '/connections?account=failed');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  revoke: async (event) => {
    const form = await formData(event);
    try { await api.revokeGrant(event, textField(form, 'grant_id')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, '/connections');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  addWorkspace: async (event) => {
    const form = await formData(event);
    try { await api.addGrantWorkspace(event, textField(form, 'grant_id'), textField(form, 'workspace_id')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, '/connections');
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  removeWorkspace: async (event) => {
    const form = await formData(event);
    try { await api.removeGrantWorkspace(event, textField(form, 'grant_id'), textField(form, 'workspace_id')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, '/connections');
  }
};
