import { readContinuation } from '#lib/server/consent.js';
/** @type {import('@sveltejs/kit').ServerLoad} */
export function load(event) {
  const code = event.url.searchParams.get('error');
  const messages = { verification: 'Sign-in could not be verified. Please start again.', expired: 'Your session expired. Sign in to continue.', unavailable: 'Sign-in is temporarily unavailable. Please try again.' };
  return { message: messages[/** @type {keyof typeof messages} */ (code)] ?? null, connection: Boolean(readContinuation(event)) };
}
