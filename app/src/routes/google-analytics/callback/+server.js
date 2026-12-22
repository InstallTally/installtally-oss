import { api } from '#lib/server/api.js';
import { signInReturn } from '#lib/server/sign-in-return.js';

/** @type {import('@sveltejs/kit').RequestHandler} */
export const GET = event => signInReturn(event, { page: 'google-analytics', name: 'Google Analytics', complete: api.completeAnalyticsLogin });
