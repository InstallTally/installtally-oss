import { BackendError } from './api.js';

/** @param {FormData} form @param {string} name */
function one(form, name) {
  const value = form.get(name);
  if (form.getAll(name).length !== 1 || typeof value !== 'string') throw new BackendError(400, 'Submit one value per field.');
  return value;
}
/** @param {FormData} form @param {'method'|'step'} kind */
export function setupForm(form, kind) {
  const setup_id = one(form, 'setup_id'), raw = one(form, 'expected_revision');
  if (!/^[a-zA-Z0-9_-]{1,200}$/.test(setup_id) || !/^[1-9][0-9]{0,8}$/.test(raw)) throw new BackendError(400, 'Reload setup before continuing.');
  const key = kind === 'method' ? 'method' : 'step_id', value = one(form, key);
  if (kind === 'method' ? !['existing','guided','assisted'].includes(value) : !/^[a-z_]{1,40}$/.test(value)) throw new BackendError(400, 'Choose an available setup action.');
  return { setup_id, expected_revision: Number(raw), [key]: value };
}

/** Read only in the private server action. Never return this value to the page. @param {FormData} form @param {string} provider */
export async function readerInput(form, provider) {
  if (one(form,'acknowledge_access') !== 'on') throw new BackendError(400,'Confirm the reader account and report access scope.');
  const file=form.get('reader');
  if (form.getAll('reader').length !== 1 || !(file instanceof File) || !file.size || file.size > 24576) throw new BackendError(400,'Choose one private reader file, up to 24 KiB.');
  if (provider === 'app_store') return {issuer_id:one(form,'issuer_id'),key_id:one(form,'key_id'),private_key:await file.text()};
  if (provider !== 'google_play') throw new BackendError(400,'Unsupported store.');
  try {
    const value=JSON.parse(await file.text());
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw Error();
    return value;
  } catch { throw new BackendError(400,'The selected reader is not a valid JSON object.'); }
}

/** @param {string} value */
export function reportBucket(value) {
  const match=value.trim().match(/^(?:gs:\/\/)?(pubsite_prod_(?:rev_)?[0-9]{1,40})(?:\/[A-Za-z0-9_./-]*)?$/);
  if (!match || value.split('/').some(part=>part==='..'||part==='.')) throw new BackendError(400,'Copy the real Google Play Cloud Storage URI or bucket name.');
  return match[1];
}
