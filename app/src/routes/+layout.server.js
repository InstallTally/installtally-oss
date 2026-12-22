/** @type {import('@sveltejs/kit').ServerLoad} */
export function load({ locals }) {
  return { website: locals.config.website, signedIn: Boolean(locals.session && locals.csrf), csrf: locals.csrf };
}
