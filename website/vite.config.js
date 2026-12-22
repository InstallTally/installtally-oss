import { defineConfig, loadEnv } from 'vite';
import { sveltekit } from '@sveltejs/kit/vite';
import adapter from '@sveltejs/adapter-static';
import { mdsvex } from 'mdsvex';
import { siteConfig, publicContent } from './site-config.mjs';
import { generateContent } from './scripts/generate-content.mjs';

export default defineConfig(({ mode }) => {
  const config = siteConfig({ ...loadEnv(mode, process.cwd(), ''), ...process.env });
  generateContent(config);
  return {
    define: { __SITE_ORIGIN__: JSON.stringify(config.origin), __SITE_RELEASE__: JSON.stringify(config.release) },
    plugins: [sveltekit({
      adapter: adapter({ strict: true }),
      files: { assets: '.generated-static' },
      extensions: ['.svelte', '.md'],
      preprocess: [{
        markup: ({ content, filename }) => filename?.endsWith('.md') ? { code: publicContent(content, config) } : undefined
      }, mdsvex({ extensions: ['.md'] })],
      paths: { origin: config.origin }
    })]
  };
});

