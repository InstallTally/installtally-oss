import { redirect } from '@sveltejs/kit';
import { api } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  try { return { workspace, products: await api.products(event, workspace.id) }; }
  catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  createProduct: async (event) => {
    const form = await formData(event);
    const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    const data = {
      name: textField(form, 'name'), slug: textField(form, 'slug'),
      android_package: textField(form, 'android_package') || null,
      ios_app_id: textField(form, 'ios_app_id') || null, web_url: textField(form, 'web_url') || null,
      apple_provider_token: textField(form, 'apple_provider_token') || null,
      timezone: textField(form, 'timezone') || 'UTC', currency: textField(form, 'currency') || 'USD',
      measurement_mode: 'aggregate'
    };
    let product;
    try { product = await api.createProduct(event, workspace.id, data); }
    catch (failure) { return actionFailure(event, failure); }
    redirect(303, `/workspaces/${workspace.id}/products/${product.id}`);
  }
};
