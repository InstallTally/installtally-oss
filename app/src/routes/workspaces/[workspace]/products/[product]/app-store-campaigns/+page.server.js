import { error } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, actionFailure, pageFailure } from '#lib/server/session.js';

const LIMIT = 500_000;

/** @param {import('@sveltejs/kit').RequestEvent} event */
async function editor(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role === 'viewer') error(403, 'You have read-only access. A workspace owner can change your role.');
  return workspace;
}
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await editor(event);
  try {
    const product = await api.product(event, workspace.id, event.params.product ?? '');
    if (!product.config.ios_app_id) error(404, 'This app has no App Store ID.');
    return { workspace, product, today: new Date().toISOString().slice(0, 10) };
  } catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  default: async (event) => {
    const workspace = await editor(event), form = await formData(event);
    try {
      const file = form.get('file');
      if (!(file instanceof File) || !file.size) throw new BackendError(400, 'Choose the CSV file you downloaded from App Store Connect.');
      if (file.size > LIMIT) throw new BackendError(400, 'Choose a CSV file of up to 500 KB.');
      return { added: await api.addAppStoreCampaigns(event, workspace.id, event.params.product ?? '', await file.text()) };
    } catch (failure) { return actionFailure(event, failure); }
  }
};
