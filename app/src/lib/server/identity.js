import { redirect } from '@sveltejs/kit';
import { cookieNames, cookieSettings, LoginLimiter } from './security.js';

/** One limit for every way to start a Google sign-in. */
export const signIns = new LoginLimiter();
export const TOO_MANY = 'Too many sign-in attempts. Try again in a minute.';

/** @typedef {import('@sveltejs/kit').RequestEvent} Event */
/**
 * Send the browser to the identity provider and remember which step it belongs to.
 * Only one step can be open: starting one ends the other.
 * @param {Event} event @param {{url:string, binding:string}} begun @param {'login'|'link'} step @param {string} refused @returns {never}
 */
export function goToIdentity(event, begun, step, refused) {
  const { config } = event.locals, names = cookieNames(config);
  const url = URL.canParse(begun.url) ? new URL(begun.url) : null;
  if (!url || typeof begun.binding !== 'string' || !/^[\w-]{43}$/.test(begun.binding) || url.origin !== config.identity || url.username || url.password) redirect(303, refused);
  event.cookies.set(names[step], begun.binding, cookieSettings(config, 600));
  event.cookies.set(names[step === 'login' ? 'link' : 'login'], '', cookieSettings(config, 0));
  redirect(303, begun.url, { external: [config.identity] });
}
