import { readFileSync, writeFileSync } from 'node:fs';
import { siteConfig } from '../site-config.mjs';

const config = siteConfig(process.env);
if (!config.release) throw new Error('The hosted marketing image requires an explicit release configuration');
const template = readFileSync(new URL('../Caddyfile.template', import.meta.url), 'utf8');
writeFileSync(new URL('../Caddyfile.generated', import.meta.url), template
  .replaceAll('@@SITE_HOST@@', new URL(config.origin).host)
  .replaceAll('@@API_ORIGIN@@', config.apiOrigin)
  .replaceAll('@@API_HOST@@', new URL(config.apiOrigin).host)
  .replaceAll('@@SITE_ORIGIN@@', config.origin));
