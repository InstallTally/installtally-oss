import { timingSafeEqual } from 'node:crypto';
import { error, fail, redirect } from '@sveltejs/kit';
import { api, BackendError } from './api.js';
import { cookieNames, cookieSettings } from './security.js';

/** @typedef {import('@sveltejs/kit').RequestEvent} Event */
/** @param {Event} event */
export function clearSession(event) {
  const names = cookieNames(event.locals.config);
  for (const name of [names.session, names.csrf]) event.cookies.set(name, '', cookieSettings(event.locals.config, 0));
  event.locals.session = null; event.locals.csrf = null; event.locals.me = null;
}
/** @param {Event} event @param {unknown} failure @returns {never} */
export function pageFailure(event, failure) {
  if (!(failure instanceof BackendError)) throw failure;
  if (failure.status === 401) { clearSession(event); redirect(303, '/login?error=expired'); }
  error(failure.status, failure.message);
}
/** @param {Event} event */
export async function requireUser(event) {
  if (!event.locals.session || !event.locals.csrf) redirect(303, '/login');
  if (!event.locals.me) {
    try { event.locals.me = await api.me(event); } catch (failure) { pageFailure(event, failure); }
  }
  return /** @type {NonNullable<App.Locals['me']>} */ (event.locals.me);
}
/** @param {Event} event @param {string} workspace */
export async function requireWorkspace(event, workspace) {
  const me = await requireUser(event);
  const match = me.workspaces.find(ws => ws.id === workspace);
  if (!match) error(403, 'This workspace is not available to your account.');
  return match;
}
/** @param {Event} event */
export async function formData(event) {
  await requireUser(event);
  const form = await event.request.formData();
  const proof = form.get('_csrf');
  const expected = event.locals.csrf;
  if (typeof proof !== 'string' || !expected || Buffer.byteLength(proof) !== Buffer.byteLength(expected) ||
      !timingSafeEqual(Buffer.from(proof), Buffer.from(expected))) error(403, 'The form expired. Reload this page and try again.');
  return form;
}
/** @param {FormData} form @param {string} key */
export function textField(form, key) {
  const value = form.get(key);
  if (value !== null && typeof value !== 'string') error(400, 'File uploads are not accepted here.');
  return String(value ?? '').trim();
}
/** @param {Event} event @param {unknown} failure */
export function actionFailure(event, failure) {
  if (!(failure instanceof BackendError)) throw failure;
  if (failure.status === 401) pageFailure(event, failure);
  return fail(failure.status, { message: failure.message });
}
