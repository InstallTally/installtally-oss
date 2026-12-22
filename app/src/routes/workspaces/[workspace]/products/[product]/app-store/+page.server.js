import { redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { formData, actionFailure, pageFailure } from '#lib/server/session.js';
import { appleOwner, field, revision, sourceId, keyInput, discoverApple } from '#lib/server/apple-connections.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  try {
    const { workspace, product } = await appleOwner(event);
    const source = event.url.searchParams.get('source');
    const [connections, connection] = await Promise.all([
      api.appleConnections(event, workspace.id, product.id, event.url.searchParams.get('after')),
      source ? api.appleConnection(event, workspace.id, product.id, source) : null
    ]);
    return { workspace, product, sourceId: source, connections, connection,
      notice: ({ saved: 'Key saved. Apple access is checked when a report is fetched.', paused: 'Imports turned off. Saved reports are kept.', resumed: 'Source enabled for the next worker cycle.', disconnected: 'Disconnected. Existing reports remain available.' })[/** @type {'saved'|'paused'|'resumed'|'disconnected'} */(event.url.searchParams.get('notice'))] ?? null };
  } catch (failure) { pageFailure(event, failure); }
}

/** @param {import('@sveltejs/kit').RequestEvent} event @param {'requests'|'reports'} stage */
async function discovery(event, stage) {
  try { return await discoverApple(event, stage); }
  catch (failure) { return actionFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  discoverRequests: event => discovery(event, 'requests'),
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  discoverReports: event => discovery(event, 'reports'),
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  save: async event => {
    let source;
    try {
      const { workspace, product } = await appleOwner(event), form = await formData(event);
      source = sourceId(form);
      const expected = revision(form), body = await keyInput(form);
      /** @type {Record<string,string>} */ const binding = {};
      if (expected === 0) {
        const selection = field(form, 'report_selection').split('|');
        if (selection.length !== 2 || !['standard', 'detailed'].includes(selection[1])) throw new BackendError(400, 'Choose an available App Store Downloads report.');
        Object.assign(binding, { request_id: field(form, 'request_id'), report_id: selection[0], variant: selection[1], granularity: field(form, 'granularity') });
      } else if (field(form, 'request_id') || field(form, 'report_selection')) {
        throw new BackendError(400, 'The report binding is fixed. Create a new source to change it.');
      }
      await api.saveApple(event, workspace.id, product.id, source, { ...body, ...binding, expected_revision: expected });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?' + new URLSearchParams({ source, notice: 'saved' }));
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  setEnabled: async event => {
    let source, enabled;
    try {
      const { workspace, product } = await appleOwner(event), form = await formData(event);
      source = sourceId(form);
      const value = field(form, 'enabled');
      if (!['true', 'false'].includes(value)) throw new BackendError(400, 'Choose pause or resume.');
      enabled = value === 'true';
      await api.setAppleEnabled(event, workspace.id, product.id, source, { enabled, expected_revision: revision(form), expected_binding_revision: revision(form, 'expected_binding_revision') });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?' + new URLSearchParams({ source, notice: enabled ? 'resumed' : 'paused' }));
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  disconnect: async event => {
    let source;
    try {
      const { workspace, product } = await appleOwner(event), form = await formData(event);
      source = sourceId(form);
      await api.disconnectApple(event, workspace.id, product.id, source, revision(form));
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?' + new URLSearchParams({ source, notice: 'disconnected' }));
  }
};
