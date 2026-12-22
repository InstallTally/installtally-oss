import { error, redirect } from '@sveltejs/kit';
import { BackendError } from '#lib/server/api.js';
import { pageFailure, requireUser } from '#lib/server/session.js';

/**
 * A provider sends the customer back with a one-time code, or with an error when they cancel.
 * @param {import('@sveltejs/kit').RequestEvent} event
 * @param {{page:string, name:string, complete:(event:import('@sveltejs/kit').RequestEvent, data:{state:string, code:string|null})=>Promise<any>}} provider
 * @returns {Promise<never>} Always a redirect or an error page.
 */
export async function signInReturn(event, { page, name, complete }) {
  await requireUser(event);
  const query = event.url.searchParams, state = query.get('state'), code = query.get('code');
  if (!state || query.getAll('state').length !== 1 || query.getAll('code').length > 1 || (!code && !query.has('error'))) {
    error(400, `This connection attempt is not valid. Open the app’s ${name} page and start again.`);
  }
  let back;
  try { back = await complete(event, { state, code: query.has('error') ? null : code }); }
  catch (failure) {
    if (failure instanceof BackendError && failure.status === 400) error(400, `This connection attempt expired. Open the app’s ${name} page and start again.`);
    pageFailure(event, failure);
  }
  const path = `/workspaces/${encodeURIComponent(back.workspace)}/products/${encodeURIComponent(back.product_id)}/${page}`;
  redirect(303, path + (back.outcome === 'choose' ? `?choose=${encodeURIComponent(back.request_id)}` : `?notice=${encodeURIComponent(back.outcome)}`));
}
