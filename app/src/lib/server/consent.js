import { randomBytes } from 'node:crypto';
import { error, redirect } from '@sveltejs/kit';
import { accountStep } from './accountStep.js';
import { api, BackendError } from './api.js';
import { cookieNames, cookieSettings, origin } from './security.js';
import { requireUser, pageFailure } from './session.js';

/** @typedef {import('@sveltejs/kit').RequestEvent} Event */
/**
 * `login` is the sign-in in progress that belongs to this request.
 * `accounts` are proofs of other Google accounts added to it, newest last.
 * `choice` is what the person had unticked, and whether changes were allowed, when they left to add an account.
 * @typedef {{request:string,binding:string,login:string|null,accounts:string[],choice?:{skipped:string[],write:boolean}|null}} Continuation
 */
/** @typedef {{link:string, email:string|null, workspaces:Array<{id:string,name:string}>}} Added */
export const MAX_ADDED = 5;
export const MAX_WORKSPACES = 50;
const secret = /^[A-Za-z0-9_-]{43}$/;
const workspaceId = /^[A-Za-z0-9_-]{1,64}$/;
/** In place of a list too long for a cookie: nothing is ticked. */
const EVERY = '*';
/** @param {Event} event @returns {Continuation|null} */
export function readContinuation(event) {
  const value = event.cookies.get(cookieNames(event.locals.config).oauth);
  if (!value) return null;
  const [request, binding, login, added = '', access = '', left = '', ...rest] = value.split('.');
  const accounts = added ? added.split('~') : [], skipped = left ? left.split('~') : [];
  if (rest.length || login === undefined || ![request, binding, ...(login ? [login] : []), ...accounts].every(part => secret.test(part)) || !['', 'read', 'write'].includes(access) || !(left === EVERY || skipped.every(part => workspaceId.test(part)))) return null;
  return { request, binding, login: login || null, accounts, choice: access ? { skipped, write: access === 'write' } : null };
}
/** @param {Event} event @param {Continuation|null} value */
export function saveContinuation(event, value) {
  const parts = value ? [value.request, value.binding, value.login ?? '', value.accounts.slice(-MAX_ADDED).join('~')] : [];
  if (value?.choice) parts.push(value.choice.write ? 'write' : 'read', value.choice.skipped.length > MAX_WORKSPACES ? EVERY : value.choice.skipped.join('~'));
  event.cookies.set(cookieNames(event.locals.config).oauth, parts.join('.'), cookieSettings(event.locals.config, value ? 600 : 0));
}
/** @param {Event} event */
export function requestHandle(event) {
  const values = event.url.searchParams.getAll('request');
  if (values.length !== 1 || !secret.test(values[0])) error(400, 'This connection request is invalid. Start again from your AI client.');
  return values[0];
}
/** @param {Event} event */
export function boundRequest(event) {
  const request = requestHandle(event), stored = readContinuation(event);
  if (!stored || stored.request !== request) error(400, 'This connection request belongs to another browser flow. Start again from your AI client.');
  return { request, binding: stored.binding };
}
/** Path of the consent page of this request, to come back to. @param {string} request @param {string} [problem] */
export function consentPath(request, problem) {
  return '/oauth/authorize?request=' + request + (problem ? '&account=' + problem : '');
}
/**
 * Workspaces of the Google accounts added to this request that the signed-in account cannot open yet.
 * A proof that expired or was used is forgotten. Adding an account again only renews its proof.
 * @param {Event} event @param {Array<{id:string}>} own @returns {Promise<{added:Added[], expired:boolean}>}
 */
export async function addedAccounts(event, own) {
  const stored = readContinuation(event);
  if (!stored?.accounts.length) return { added: [], expired: false };
  const seen = new Set(own.map(item => item.id));
  /** @type {Added[]} */
  const added = [];
  let expired = false;
  for (const link of stored.accounts) {
    let offer;
    try { offer = await api.accountLink(event, link); }
    catch (failure) { if (!(failure instanceof BackendError) || failure.status !== 400) throw failure; expired = true; continue; }
    const again = offer.email && added.find(account => account.email === offer.email);
    if (again) { again.link = link; continue; }
    const workspaces = offer.workspaces.filter((/** @type {{id:string,joined:boolean}} */ item) => !item.joined && !seen.has(item.id));
    for (const item of workspaces) seen.add(item.id);
    added.push({ link, email: offer.email, workspaces });
  }
  if (added.length < stored.accounts.length) saveContinuation(event, { ...stored, accounts: added.map(item => item.link) });
  return { added, expired };
}
/** @param {Event} event @param {string} callback */
export function callbackUrl(event, callback) {
  let url;
  try {
    url = new URL(callback);
    if (url.username || url.password || url.hash || /[\x00-\x20\x7f]/.test(callback)) throw new Error();
    origin(url.origin);
  } catch { error(502, 'The service returned an invalid client callback.'); }
  event.locals.oauthCallbackOrigin = url.origin;
  return url;
}
/** @param {Event} event */
export async function loadConsent(event) {
  const request = requestHandle(event);
  let stored = readContinuation(event);
  if (!stored || stored.request !== request) stored = { request, binding: randomBytes(32).toString('base64url'), login: null, accounts: [] };
  const data = { request, binding: stored.binding };
  try { await api.oauthStart(event, data); }
  catch (failure) { pageFailure(event, failure); }
  saveContinuation(event, stored);
  const me = await requireUser(event);
  let consent, accounts;
  try { consent = await api.oauthConsent(event, data); accounts = await addedAccounts(event, me.workspaces); }
  catch (failure) { pageFailure(event, failure); }
  callbackUrl(event, consent.redirect_uri);
  const step = accountStep(accounts.expired ? 'expired' : event.url.searchParams.get('account'), me.contact.email);
  return { consent, workspaces: me.workspaces, request, email: me.contact.email, step: step?.ok ? null : step, choice: stored.choice ? { ...stored.choice, none: stored.choice.skipped[0] === EVERY } : null, added: accounts.added.map(({ email, workspaces }) => ({ email, workspaces })) };
}
/** @param {Event} event @param {string} registered @param {string} returned @returns {never} */
export function returnToClient(event, registered, returned) {
  const base = callbackUrl(event, registered);
  let destination;
  try {
    destination = new URL(returned);
    if (destination.origin !== base.origin || destination.pathname !== base.pathname || destination.hash || destination.username || destination.password) throw new Error();
    for (const key of base.searchParams.keys()) {
      if (JSON.stringify(base.searchParams.getAll(key)) !== JSON.stringify(destination.searchParams.getAll(key))) throw new Error();
    }
  } catch { error(502, 'The service returned an invalid authorization response.'); }
  saveContinuation(event, null);
  redirect(303, destination.href, { external: [base.origin] });
}
