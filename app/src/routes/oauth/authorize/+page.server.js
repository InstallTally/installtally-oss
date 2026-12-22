import { error, fail, redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { accountStep } from '#lib/server/accountStep.js';
import { addedAccounts, boundRequest, loadConsent, callbackUrl, consentPath, MAX_ADDED, MAX_WORKSPACES, readContinuation, returnToClient, saveContinuation } from '#lib/server/consent.js';
import { goToIdentity, signIns, TOO_MANY } from '#lib/server/identity.js';
import { formData, requireUser, textField, actionFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export const load = loadConsent;
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  decide: async (event) => {
    const form = await formData(event), pending = boundRequest(event);
    const decision = textField(form, 'decision');
    if (!['approve', 'deny'].includes(decision) || ['decision', 'write'].some(key => form.getAll(key).length > 1)) error(400, 'Choose whether to allow this connection.');
    const chosen = form.getAll('workspace_id').map(String);
    const kept = { chosen, write: form.get('write') === 'true' };
    if (decision === 'approve' && chosen.length === 0) return fail(400, { ...kept, message: 'Select at least one workspace.' });
    if (decision === 'approve' && chosen.length > MAX_WORKSPACES) return fail(400, { ...kept, message: `Select up to ${MAX_WORKSPACES} workspaces.` });
    let consent, result;
    try {
      consent = await api.oauthConsent(event, pending);
      callbackUrl(event, consent.redirect_uri);
      if (decision === 'deny') result = await api.oauthDeny(event, pending);
      else {
        const own = (await requireUser(event)).workspaces, { added, expired } = await addedAccounts(event, own);
        const offered = [...own, ...added.flatMap(account => account.workspaces)].map(item => item.id);
        if (!chosen.every(id => offered.includes(id))) return fail(400, { ...kept, message: expired ? accountStep('expired', null)?.message : 'A workspace you selected is no longer available. Check the list and choose again.' });
        const links = added.filter(account => account.workspaces.some(item => chosen.includes(item.id))).map(account => account.link);
        // The service shares and approves in one step, so a refused connection shares nothing.
        result = await api.oauthApprove(event, { ...pending, workspace_ids: chosen, scopes: kept.write ? ['fpmeasure:read', 'fpmeasure:write'] : ['fpmeasure:read'], ...(links.length ? { account_links: links } : {}) });
      }
    } catch (failure) {
      const refused = actionFailure(event, failure);
      return fail(refused.status, { ...kept, ...refused.data });
    }
    returnToClient(event, consent.redirect_uri, result.url);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  createWorkspace: async (event) => {
    const form = await formData(event), pending = boundRequest(event);
    try {
      await api.oauthConsent(event, pending);
      await api.createWorkspace(event, textField(form, 'name'));
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, consentPath(pending.request));
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  anotherAccount: async (event) => {
    const form = await formData(event), { request } = boundRequest(event);
    const chosen = form.getAll('workspace_id').map(String), write = form.get('write') === 'true';
    const choice = { skipped: form.getAll('offered').map(String).filter(id => !chosen.includes(id)), write };
    if ((readContinuation(event)?.accounts.length ?? 0) >= MAX_ADDED) return fail(400, { chosen, write, message: `You can add up to ${MAX_ADDED} accounts at a time. Allow this connection first, then add more under AI connections.` });
    if (!signIns.allow(event.getClientAddress())) return fail(429, { chosen, write, message: TOO_MANY });
    let begun;
    try { begun = await api.startAccountLink(event); }
    catch (failure) {
      const refused = actionFailure(event, failure);
      return fail(refused.status, { chosen, write, ...refused.data });
    }
    const stored = readContinuation(event);
    if (stored) saveContinuation(event, { ...stored, login: begun.binding, choice });
    goToIdentity(event, begun, 'link', consentPath(request, 'failed'));
  }
};
