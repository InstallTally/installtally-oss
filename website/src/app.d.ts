declare global {
  const __SITE_ORIGIN__: string;
  const __SITE_RELEASE__: boolean;
}
declare module '*.md' {
  import type { Component } from 'svelte';
  export const metadata: { title: string; description: string; section: string; order?: number };
  const component: Component;
  export default component;
}
export {};

