import { error } from '@sveltejs/kit';
import { documents } from '#lib/catalog.js';
export function entries() { return documents.map(({ slug }) => ({ slug })); }
/** @type {import('./$types').PageLoad} */
export function load({ params }) {
  const slug = params.slug.replace(/\/$/, '');
  const document = documents.find((item) => item.slug === slug);
  if (!document) error(404, 'Page not found');
  return { document };
}

