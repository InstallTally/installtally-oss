import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { clearSession, formData } from '#lib/server/session.js';
import { saveContinuation } from '#lib/server/consent.js';

/** @type {import('@sveltejs/kit').RequestHandler} */
export async function POST(event) {
  const form = await formData(event);
  try { await api.logout(event, form.get('all') === 'true'); }
  catch (failure) {
    if (!(failure instanceof BackendError)) throw failure;
    if (failure.status !== 401) error(failure.status, 'Sign-out could not be confirmed. Please try again.');
  }
  clearSession(event);
  saveContinuation(event, null);
  redirect(303, '/login');
}
