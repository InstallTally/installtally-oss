/** @param {Record<string, string | undefined>} env */
export function siteConfig(env) {
  const release = env.SITE_RELEASE === 'true';
  const origin = new URL(env.PUBLIC_SITE_URL || 'https://fpmeasure.example');
  if (origin.protocol !== 'https:' || origin.username || origin.password || origin.search || origin.hash || origin.pathname !== '/') {
    throw new Error('PUBLIC_SITE_URL must be a bare HTTPS origin.');
  }
  if (release && (!env.PUBLIC_SITE_URL || origin.hostname.endsWith('.example') || origin.hostname === 'localhost' || !origin.hostname.includes('.'))) {
    throw new Error('A release requires an explicitly configured production domain.');
  }
  const api = new URL(env.PUBLIC_API_ORIGIN || 'https://api.fpmeasure.example');
  if (api.protocol !== 'https:' || api.username || api.password || api.search || api.hash || api.pathname !== '/') {
    throw new Error('PUBLIC_API_ORIGIN must be a bare HTTPS origin, without /mcp.');
  }
  if (release && (!env.PUBLIC_API_ORIGIN || api.hostname.endsWith('.example') || api.hostname === 'localhost' || !api.hostname.includes('.'))) {
    throw new Error('A release requires an explicitly configured API origin.');
  }
  return { origin: origin.origin, release, apiOrigin: api.origin, mcpUrl: api.origin + '/mcp' };
}

/** Use the same values in rendered Markdown and downloadable retrieval artifacts.
 * @param {string} content
 * @param {{apiOrigin: string, mcpUrl: string}} config
 */
export function publicContent(content, config) {
  return content.replaceAll('@@API_ORIGIN@@', config.apiOrigin).replaceAll('@@MCP_URL@@', config.mcpUrl);
}
