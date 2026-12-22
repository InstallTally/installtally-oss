import { redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { goToIdentity, signIns, TOO_MANY } from '#lib/server/identity.js';
import { readContinuation, saveContinuation } from '#lib/server/consent.js';

/** @type {import('@sveltejs/kit').RequestHandler} */
export async function POST(event) {
  if (!signIns.allow(event.getClientAddress())) return new Response(TOO_MANY, { status: 429, headers: { 'Retry-After': '60' } });
  let result;
  try { result = await api.start(event); }
  catch (failure) { if (failure instanceof BackendError) redirect(303, '/login?error=unavailable'); throw failure; }
  const continuation = readContinuation(event);
  if (continuation) saveContinuation(event, { ...continuation, login: result.binding });
  goToIdentity(event, result, 'login', '/login?error=verification');
}
