import { readdirSync, readFileSync, mkdirSync, rmSync, cpSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'yaml';
import { publicContent } from '../site-config.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
function markdownFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? markdownFiles(join(dir, entry.name)) : entry.isFile() && entry.name.endsWith('.md') ? [join(dir, entry.name)] : []);
}

/** Generate only from reviewed website content; never from repository docs or reports. */
export function generateContent(config) {
  const { origin, release, apiOrigin, mcpUrl } = config;
  const contentRoot = join(root, 'src/content');
  const output = join(root, '.generated-static');
  rmSync(output, { recursive: true, force: true });
  mkdirSync(output, { recursive: true });
  cpSync(join(root, 'static'), output, { recursive: true });
  const contractPath = join(output, 'contracts/openapi.json');
  const openapi = JSON.parse(readFileSync(contractPath, 'utf8'));
  openapi.servers = [{ url: apiOrigin, description: 'InstallTally API origin configured for this website build.' }];
  writeFileSync(contractPath, JSON.stringify(openapi, null, 2) + '\n');
  const pages = markdownFiles(contentRoot).sort().map((file) => {
    const source = publicContent(readFileSync(file, 'utf8'), config);
    const match = source.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/);
    if (!match) throw new Error('Missing Markdown frontmatter: ' + file);
    const meta = parse(match[1]);
    const slug = relative(contentRoot, file).replace(/\\/g, '/').replace(/\.md$/, '');
    if (!/^[a-z0-9/-]+$/.test(slug) || typeof meta.title !== 'string' || typeof meta.description !== 'string' || meta.description.length < 40) throw new Error('Invalid public metadata: ' + file);
    const path = '/' + slug + '/';
    const text = '# ' + meta.title + '\n\n' + 'Source: ' + origin + path + '\n\n' + match[2].trim() + '\n';
    const target = resolve(output, slug + '.md');
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, text);
    return { ...meta, path, text };
  });
  const escapeXml = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
  writeFileSync(join(output, 'sitemap.xml'), '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    ['/', ...pages.map((p) => p.path)].map((path) => '  <url><loc>' + escapeXml(origin + path) + '</loc></url>').join('\n') + '\n</urlset>\n');
  const searchable = release ? 'Allow: /' : 'Disallow: /';
  const search = ['*', 'Googlebot', 'Bingbot', 'OAI-SearchBot', 'Claude-SearchBot', 'Claude-User', 'PerplexityBot'];
  writeFileSync(join(output, 'robots.txt'), search.map((bot) => 'User-agent: ' + bot + '\n' + searchable).join('\n\n') +
    '\n\nUser-agent: GPTBot\nDisallow: /\n\nUser-agent: ClaudeBot\nDisallow: /\n\nSitemap: ' + origin + '/sitemap.xml\n');
  const intro = '# InstallTally\n\n> Completely free, privacy-first app acquisition measurement. Aggregate by default, no attribution SDK.\n\nUse source-labelled provider reports. A click does not prove an install. Existing provisioned bearers remain available. Customer panel: https://app.installtally.com/login . Sign in with Google to create a free workspace. Google Play and App Store reports import automatically every day once report access is connected. Not yet verified: an end-to-end test in Codex and Claude from a new account.\n\nAPI origin: ' + apiOrigin + '\nMCP endpoint: ' + mcpUrl + '\n\n';
  writeFileSync(join(output, 'llms.txt'), intro + '## Documentation and guides\n\n' + pages.map((p) => '- [' + p.title + '](' + origin + p.path + '): ' + p.description).join('\n') + '\n\nMarkdown is available at the same path with .md instead of the trailing slash.\n');
  writeFileSync(join(output, 'llms-full.txt'), intro + pages.map((p) => p.text).join('\n---\n\n'));
}

