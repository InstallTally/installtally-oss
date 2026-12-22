#!/usr/bin/env node
// Tell Bing, Yandex, Seznam and Naver about the pages in the sitemap through IndexNow.
// Usage: node scripts/submit-indexnow.mjs [--dry-run] [--sitemap <url-or-file>]
// The key is public by design. static/<key>.txt must be served at the site root.
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';

export const KEY = '7c3e9a41b5d84f02a6e1c8d93b70f5a2';
export const HOST = 'installtally.com';
export const ENDPOINT = 'https://api.indexnow.org/indexnow';
export const DEFAULT_SITEMAP = 'https://' + HOST + '/sitemap.xml';

export function urlsFromSitemap(xml) {
  const urls = [...xml.matchAll(/<loc>(.*?)<\/loc>/g)].map((m) => m[1].replace(/&amp;/g, '&'));
  return [...new Set(urls)];
}

export function buildPayload(urls) {
  if (!urls.length) throw new Error('The sitemap has no URLs.');
  for (const url of urls) {
    if (new URL(url).hostname !== HOST) throw new Error('URL is not on ' + HOST + ': ' + url);
  }
  return { host: HOST, key: KEY, keyLocation: 'https://' + HOST + '/' + KEY + '.txt', urlList: urls };
}

export async function submit(urls, fetchImpl = fetch) {
  const payload = buildPayload(urls);
  const response = await fetchImpl(ENDPOINT, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
    body: JSON.stringify(payload),
  });
  if (response.status !== 200 && response.status !== 202) {
    throw new Error('IndexNow answered ' + response.status + ', expected 200 or 202.');
  }
  return { status: response.status, count: urls.length };
}

async function readSitemap(source) {
  if (/^https?:\/\//.test(source)) {
    const response = await fetch(source);
    if (!response.ok) throw new Error('Sitemap answered ' + response.status + ': ' + source);
    return response.text();
  }
  return readFile(source, 'utf8');
}

async function main(argv) {
  const dryRun = argv.includes('--dry-run');
  const at = argv.indexOf('--sitemap');
  const urls = urlsFromSitemap(await readSitemap(at >= 0 ? argv[at + 1] : DEFAULT_SITEMAP));
  if (dryRun) {
    buildPayload(urls);
    console.log('Dry run: would submit ' + urls.length + ' URLs.');
    return;
  }
  const result = await submit(urls);
  console.log(new Date().toISOString() + ' IndexNow answered ' + result.status + ' for ' + result.count + ' URLs.');
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(error.message);
    process.exit(1);
  });
}
