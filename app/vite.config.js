import { defineConfig } from 'vite';
import { sveltekit } from '@sveltejs/kit/vite';
import adapter from '@sveltejs/adapter-node';
import { origin } from './src/lib/server/security.js';

export default defineConfig({ build: { assetsInlineLimit: 0 }, plugins: [
  {
    name: 'fpmeasure-explicit-build-origin',
    apply: 'build',
    buildStart() {
      if (!process.env.ORIGIN) throw new Error('Set ORIGIN before building the application');
    }
  },
  sveltekit({ adapter: adapter(), paths: process.env.ORIGIN ? { origin: origin(process.env.ORIGIN) } : {} })
] });
