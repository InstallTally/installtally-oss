/** @typedef {{title: string, description: string, section: string, order?: number}} Metadata */
/** @typedef {{default: import('svelte').Component, metadata: Metadata}} Document */
const modules = import.meta.glob('../content/**/*.md', { eager: true });
export const documents = Object.entries(modules).map(([file, value]) => {
  const document = /** @type {Document} */ (value);
  const slug = file.replace('../content/', '').replace(/\.md$/, '');
  return { slug, path: '/' + slug + '/', ...document.metadata, component: document.default };
}).sort((a, b) => (a.order ?? 99) - (b.order ?? 99) || a.slug.localeCompare(b.slug));

