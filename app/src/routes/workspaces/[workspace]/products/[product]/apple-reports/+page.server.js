import { api } from '#lib/server/api.js';
import { appleQuery } from '#lib/server/apple-report-query.js';
import { requireWorkspace, pageFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  try {
    const query = appleQuery(event.url.searchParams, ['after']);
    const [product, index] = await Promise.all([
      api.product(event, workspace.id, event.params.product ?? ''),
      api.appleSources(event, workspace.id, event.params.product ?? '', query)
    ]);
    return { workspace, product, index, canManage: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.app_store_connections) && Boolean(product.config.ios_app_id) };
  } catch (failure) { pageFailure(event, failure); }
}
