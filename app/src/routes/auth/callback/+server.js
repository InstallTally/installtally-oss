import { redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { cookieNames, cookieSettings } from '#lib/server/security.js';
import { consentPath, readContinuation, saveContinuation } from '#lib/server/consent.js';

/** @type {import('@sveltejs/kit').RequestHandler} */
export async function GET(event) {
  const config = event.locals.config;
  const names = cookieNames(config);
  const binding = event.cookies.get(names.login);
  const link = event.cookies.get(names.link);
  for (const name of [names.login, names.link]) event.cookies.set(name, '', cookieSettings(config, 0));
  const state = event.url.searchParams.get('state');
  const code = event.url.searchParams.get('code');
  const answered = state && code && !event.url.searchParams.has('error') && event.url.searchParams.getAll('state').length === 1 && event.url.searchParams.getAll('code').length === 1;
  if (link) {
    // Adding another account: the person stays signed in and returns to the page that asked.
    const stored = readContinuation(event);
    const consent = stored?.login === link ? { ...stored, login: null } : null;
    /** @param {string} problem */
    const back = problem => consent ? consentPath(consent.request, problem) : '/connections?account=' + problem;
    if (consent) saveContinuation(event, consent);
    if (!answered) redirect(303, back('failed'));
    let proven;
    try { proven = await api.completeAccountLink(event, { binding: link, state, code }); }
    catch (failure) { if (failure instanceof BackendError) redirect(303, back('failed')); throw failure; }
    if (!proven.link) redirect(303, back(proven.problem));
    if (!consent) redirect(303, '/connections/account/' + proven.link);
    saveContinuation(event, { ...consent, accounts: [...consent.accounts, proven.link] });
    redirect(303, consentPath(consent.request));
  }
  if (!binding || !answered) redirect(303, '/login?error=verification');
  let result;
  try { result = await api.complete(event, { binding, state, code, previous_token: event.locals.session }); }
  catch (failure) { if (failure instanceof BackendError) redirect(303, '/login?error=verification'); throw failure; }
  if (!/^[\w-]{43}$/.test(result.token) || !/^[\w-]{43}$/.test(result.csrf_token) || !Number.isFinite(result.expires_at)) redirect(303, '/login?error=verification');
  const age = Math.min(43200, Math.floor(result.expires_at - Date.now() / 1000));
  if (age <= 0) redirect(303, '/login?error=verification');
  event.cookies.set(names.session, result.token, cookieSettings(config, age));
  event.cookies.set(names.csrf, result.csrf_token, cookieSettings(config, age));
  const continuation = readContinuation(event);
  if (continuation?.login === binding) {
    saveContinuation(event, { ...continuation, login: null });
    redirect(303, consentPath(continuation.request));
  }
  saveContinuation(event, null);
  redirect(303, '/');
}
