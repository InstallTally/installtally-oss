import { error, fail, redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { requireUser, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';
import { observeAi, observeApps } from '#lib/server/setup-observations.js';
import { isConnected } from '#lib/connections.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const me = await requireUser(event);
  const workspaceId = event.url.searchParams.get('workspace');
  const workspace = me.workspaces.find(item => item.id === workspaceId) ?? null;
  if (workspaceId && !workspace) error(403, 'This workspace is not available to your account.');
  let ai, overview;
  try { [ai, overview] = await Promise.all([observeAi(event, workspace?.id ?? null, workspace?.role), me.workspaces.length ? observeApps(event) : null]); }
  catch (failure) { pageFailure(event, failure); }
  const client = event.url.searchParams.get('client') === 'claude' ? 'claude' : 'codex';
  const platform = ['ios', 'android', 'both'].includes(event.url.searchParams.get('platform') ?? '') ? event.url.searchParams.get('platform') : 'auto';
  const notice = event.url.searchParams.get('news') !== 'saved' || me.contact.news === null ? null
    : me.contact.news ? `Saved. We will send news to ${me.contact.email}. You can change this under Account and sessions.` : 'Saved. News by email stays off. You can change this under Account and sessions.';
  // An account with an app sees its apps; setup steps stay open until a source is connected or someone asks for them.
  const apps = overview?.some(item => item.products.length) ? overview : null;
  const connected = Boolean(apps?.some(item => item.products.some((/** @type {any} */ product) => isConnected(product.connections))));
  const setupOpen = !connected || ['workspace', 'client', 'platform'].some(name => event.url.searchParams.has(name));
  return { me, notice, apps, ai, setupOpen, mcpUrl: event.locals.config.service + '/mcp', client, platform, selectedWorkspace: workspace, aiAuthorized: ai.state === 'authorized' || (workspace?.role === 'viewer' && ai.state === 'read_only'),
    setup: [
      { id: 'account', title: 'Account', state: 'complete', label: 'Signed in', detail: 'Your InstallTally account is ready. You can measure multiple apps in one workspace.' },
      { id: 'workspace', title: 'Workspace', state: me.workspaces.length ? 'complete' : 'missing',
        label: workspace ? workspace.name : me.workspaces.length ? 'Workspace available' : 'Create your workspace',
        detail: workspace ? 'AI access below is checked for this workspace.' : me.workspaces.length ? 'Open a workspace below to see its apps and their setup status.' : 'Create a workspace during AI sign-in, or use the manual option below.',
        href: me.workspaces.length ? '#your-workspaces' : '#agent-setup-title', action: me.workspaces.length ? 'Open a workspace' : 'Connect AI to continue' },
      { id: 'ai', title: workspace ? `AI access · ${workspace.name}` : 'AI access', ...ai,
        href: '#agent-setup-title', action: ai.state === 'authorized' ? 'Run or resume setup' : 'Connect your AI app' }
    ] };
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  createWorkspace: async (event) => {
    const form = await formData(event);
    let workspace;
    try { workspace = await api.createWorkspace(event, textField(form, 'name')); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, `/workspaces/${workspace.id}`);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  news: async (event) => {
    const granted = textField(await formData(event), 'granted');
    if (granted !== 'true' && granted !== 'false') return fail(400, { message: 'Choose whether you want news by email.' });
    try { await api.chooseNews(event, granted === 'true'); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, '/?news=saved');
  }
};
