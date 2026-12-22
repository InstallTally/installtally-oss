import { BackendError } from './api.js';

/** @param {URLSearchParams} params @param {string[]} allowed */
export function appleQuery(params, allowed) {
  /** @type {Record<string,string>} */ const result = {};
  for (const [key, value] of params) {
    if (!allowed.includes(key) || key in result || value.length > 200 || !value) throw new BackendError(400, 'Invalid Apple report selection.');
    result[key] = value;
  }
  return result;
}
