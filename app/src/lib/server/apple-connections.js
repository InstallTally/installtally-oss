import { error } from '@sveltejs/kit';
import { api, BackendError } from './api.js';
import { requireWorkspace, formData, textField } from './session.js';

/** @typedef {import('@sveltejs/kit').RequestEvent} Event */
/** @param {Event} event */
export async function appleOwner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can manage Apple connections.');
  if (!event.locals.me?.capabilities?.app_store_connections) error(404, 'App Store connections are not enabled on this service.');
  const product = await api.product(event, workspace.id, event.params.product ?? '');
  if (!product.config.ios_app_id) error(400, 'This product needs an App Store app ID.');
  return { workspace, product };
}
/** @param {FormData} form @param {string} name */
export function field(form, name) {
  if (form.getAll(name).length > 1) throw new BackendError(400, 'Submit one value per field.');
  return textField(form, name);
}
/** @param {FormData} form @param {string} [name] */
export function revision(form, name = 'expected_revision') {
  const value = field(form, name);
  if (!/^[0-9]{1,9}$/.test(value)) throw new BackendError(400, 'Reload the connection before trying again.');
  return Number(value);
}
/** @param {FormData} form */
export function sourceId(form) {
  const source = field(form, 'source_id');
  if (!/^[a-z0-9][a-z0-9_-]{0,62}$/.test(source)) throw new BackendError(400, 'Use a source name with lowercase letters, numbers, underscores or hyphens.');
  return source;
}
/** @param {FormData} form */
export async function keyInput(form) {
  const file = form.get('private_key');
  if (form.getAll('private_key').length !== 1 || !(file instanceof File) || file.size === 0 || file.size > 24576) throw new BackendError(400, 'Choose one Apple .p8 private key, up to 24 KiB.');
  if (field(form, 'acknowledge_team_key_access') !== 'on') throw new BackendError(400, 'Confirm that you are authorized to use this team API key.');
  return { credentials: { issuer_id: field(form, 'issuer_id'), key_id: field(form, 'key_id'), private_key: await file.text() }, acknowledge_team_key_access: true };
}
/** @param {Event} event @param {'requests'|'reports'} stage */
export async function discoverApple(event, stage) {
  const { workspace, product } = await appleOwner(event), form = await formData(event);
  const source = sourceId(form), body = await keyInput(form);
  const requestId = stage === 'reports' ? field(form, 'request_id') : null;
  const result = await api.discoverApple(event, workspace.id, product.id, stage, { ...body, ...(requestId !== null ? { request_id: requestId } : {}) });
  // Only source/report selection metadata crosses back to the browser.
  return { stage, sourceId: source, requestId, ...result };
}
