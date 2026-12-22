/** Local MCP private transfer. Secrets stay in this process and direct TLS requests. */
import { constants as cryptoConstants, createDecipheriv, generateKeyPairSync, privateDecrypt, randomBytes } from 'node:crypto';
import { constants } from 'node:fs';
import { open, realpath } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createInterface } from 'node:readline';
import { bootstrap, BootstrapError, loadCredential } from '../skills/setup-app-store-reports/scripts/apple-bootstrap.mjs';
import { prepareAppleReader, createGoogleReaderKey, inspectGoogleContext, listGoogleReaderCandidates, StoreAccessError, storeAccessBlocker } from './store-access.mjs';
import { checkPluginVersion, installedVersion } from './check-plugin-version.mjs';
import { createReaderPicker } from './private-reader-picker.mjs';

const AAD = Buffer.from('installtally-private-handoff-v1');
const ID = /^[A-Za-z0-9_-]{43}$/;
const MAX_BYTES = 32768;
const fail = code => { throw new Error(`Private MCP operation failed (${code})`); };
function origin(value) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.origin !== value || url.username || url.password) fail('origin');
    return value;
  } catch { fail('origin'); }
}
function bytes(value, maximum) {
  if (typeof value !== 'string' || value.length > maximum * 2 || !/^[A-Za-z0-9_-]+$/.test(value)) fail('envelope');
  const result = Buffer.from(value, 'base64url');
  if (result.length > maximum || result.toString('base64url') !== value) fail('envelope');
  return result;
}
async function credentialFile(path) {
  let handle;
  try {
    handle = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    const info = await handle.stat();
    if (!info.isFile() || info.size > MAX_BYTES || (process.platform !== 'win32'
      && ((info.mode & 0o077) || info.uid !== process.getuid()))) fail('private_file');
    const buffer = Buffer.alloc(MAX_BYTES + 1);
    try {
      const { bytesRead } = await handle.read(buffer, 0, buffer.length, 0);
      if (bytesRead > MAX_BYTES) fail('private_file');
      const value = JSON.parse(buffer.subarray(0, bytesRead).toString('utf8'));
      if (!value || typeof value !== 'object' || Array.isArray(value)) fail('private_file');
      return value;
    } finally { buffer.fill(0); }
  } catch { fail('private_file'); }
  finally { await handle?.close(); }
}
async function document(response) {
  if (response.status !== 200 || response.headers.get('content-type')?.split(';')[0].trim() !== 'application/json'
    || Number(response.headers.get('content-length') || 0) > MAX_BYTES || !response.body) fail('upload_not_confirmed');
  const chunks = []; let length = 0;
  for await (const chunk of response.body) {
    length += chunk.length; if (length > MAX_BYTES) fail('upload_not_confirmed'); chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

export function createTransfers({ apiOrigin = 'https://api.installtally.com', fetchImpl = fetch,
  clock = () => Math.floor(Date.now() / 1000), consumeSelection } = {}) {
  const trustedOrigin = origin(apiOrigin), sessions = new Map();
  function prune() { for (const [id, session] of sessions) if (session.expires_at <= clock()) sessions.delete(id); }
  return {
    async prepare({ setup, credential_file, selection_id }) {
      prune();
      if (!setup || !['app_store', 'google_play'].includes(setup.provider)
        || ['id', 'workspace', 'product_id', 'destination'].some(key => typeof setup[key] !== 'string'
          || !/^[A-Za-z0-9._-]{1,200}$/.test(setup[key]))
        || (selection_id ? typeof consumeSelection !== 'function' : typeof credential_file !== 'string' || !isAbsolute(credential_file) || credential_file.length > 4096)) fail('configuration');
      if (sessions.size >= 8) fail('capacity');
      const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 3072 });
      const recipient_id = randomBytes(32).toString('base64url'), expires_at = clock() + 300;
      const credentials = selection_id ? consumeSelection(selection_id, setup.provider) : null;
      sessions.set(recipient_id, { setup: { ...setup }, credential_file, credentials, privateKey, expires_at });
      setTimeout(() => sessions.delete(recipient_id), 300000).unref();
      return { recipient_id, recipient_public_key: publicKey.export({ type: 'spki', format: 'pem' }).toString(), expires_at };
    },
    async prepareSelected({ setup, selection_id }) {
      if (typeof selection_id !== 'string' || !selection_id) fail('selection');
      return this.prepare({ setup, selection_id });
    },
    async complete({ recipient_id, envelope }) {
      prune(); const session = sessions.get(recipient_id); sessions.delete(recipient_id);
      if (!session) fail('recipient_unavailable');
      let key, plain;
      try {
        if (!envelope || envelope.version !== 1 || Object.keys(envelope).sort().join(',') !== 'ciphertext,key,nonce,version') fail('envelope');
        key = privateDecrypt({ key: session.privateKey, oaepHash: 'sha256', padding: cryptoConstants.RSA_PKCS1_OAEP_PADDING }, bytes(envelope.key, 512));
        const nonce = bytes(envelope.nonce, 12), ciphertext = bytes(envelope.ciphertext, 8192);
        if (nonce.length !== 12 || ciphertext.length <= 16 || key.length !== 32) fail('envelope');
        const decipher = createDecipheriv('aes-256-gcm', key, nonce);
        decipher.setAAD(AAD); decipher.setAuthTag(ciphertext.subarray(-16));
        plain = Buffer.concat([decipher.update(ciphertext.subarray(0, -16)), decipher.final()]);
        const payload = JSON.parse(plain.toString('utf8'));
        if (payload.recipient_id !== recipient_id || !ID.test(payload.token)
          || payload.upload_url !== trustedOrigin + '/private/provider-handoff'
          || !Number.isSafeInteger(payload.expires_at) || payload.expires_at <= clock() || payload.expires_at > clock() + 300
          || payload.setup_id !== session.setup.id
          || ['workspace', 'product_id', 'provider', 'destination'].some(key => payload[key] !== session.setup[key])) fail('binding');
        const credentials = session.credentials ?? await credentialFile(session.credential_file);
        const response = await fetchImpl(payload.upload_url, { method: 'PUT', redirect: 'manual',
          signal: AbortSignal.timeout(15000), headers: { Authorization: `ProviderHandoff ${payload.token}`,
            'Content-Type': 'application/json', Accept: 'application/json', 'User-Agent': 'installtally-private-companion/1' },
          body: JSON.stringify({ credentials }) });
        const result = await document(response);
        if (result.id !== session.setup.id || result.credential_saved !== true || result.state !== 'configuring'
          || ['workspace', 'product_id', 'provider', 'destination'].some(key => result[key] !== session.setup[key])) fail('upload_not_confirmed');
        return { setup_id: session.setup.id, state: 'credentials_saved', provider: session.setup.provider,
          provider_access_verified: false, next_action: 'Resume provider setup through the authenticated InstallTally MCP.' };
      } catch { fail('transfer_not_confirmed'); }
      finally { key?.fill(0); plain?.fill(0); }
    },
    cancel({ recipient_id }) { sessions.delete(recipient_id); return { state: 'local_recipient_discarded' }; }
  };
}

const string = { type: 'string' };
const object = properties => ({ type: 'object', additionalProperties: false, properties, required: Object.keys(properties) });
const tools = [
  { name: 'select_private_reader', description: 'Open a native macOS private file chooser after the owner chooses existing/guided access. Read a Google JSON or Apple p8 only inside the companion. Returns an opaque five-minute handle and public reader metadata, never file paths or keys. For Apple, supply public issuer/key IDs and explicit Sales and Reports role acknowledgment; this records owner confirmation, not API verification. Unsupported platforms return unavailable. Does not authorize transfer.',
    inputSchema: object({ provider: { enum: ['app_store','google_play'] }, issuer_id: string, key_id: string, acknowledge_sales_reader: { type:'boolean' } }) },
  { name: 'prepare_selected_transfer', description: 'Prepare a private transfer recipient from an owner-selected opaque file handle. Requires the owner’s approval for this exact reader, workspace and destination. No paths or key contents. Continue with the remote prepare_provider_handoff and local complete_private_transfer tools.',
    inputSchema: object({ setup: object({ id:string,workspace:string,product_id:string,provider:{enum:['app_store','google_play']},destination:string }), selection_id:string }) },
  { name: 'check_plugin_version', description: 'Read this loaded plugin’s own manifests and fixed public stable-release metadata. No shell access, credentials or update execution. Reuse once per top-level setup/doctor.', inputSchema: object({}) },
  { name: 'inspect_google_context', description: 'Read only the current local gcloud account and project configuration. Returns validated nonsecret metadata, never tokens, and does not verify authentication, enumerate accounts, log in or change configuration.', inputSchema: object({}) },
  { name: 'list_google_reader_candidates', description: 'Read bounded service-account email/disabled metadata in one exact selected Google project using one exact existing local gcloud account. No keys, other projects or permission changes. Project names and candidate emails do not prove Play app/report access.', inputSchema: object({ account: string, project_id: string }) },
  { name: 'prepare_apple_reader', description: 'Package an owner-selected existing Apple Sales and Reports p8 key into a private reader JSON without exposing its contents. Does not create an Apple key, verify its role, upload it or authorize transfer. Output is outside version control; repeated calls reuse the same reader.',
    inputSchema: object({ issuer_id: string, key_id: string, private_key_path: string, private_directory: string, acknowledge_sales_reader: { type: 'boolean' } }) },
  { name: 'create_google_reader_key', description: 'Create one private JSON key for an explicitly approved existing Google service account using the selected already-authorized local gcloud account. Requires action-specific approval. Does not create projects/accounts, grant IAM/Play access or upload the key. Reuses a completed result; uncertain creation blocks retries.',
    inputSchema: object({ account: string, project_id: string, service_account: string, private_directory: string, approve_create: { type: 'boolean' } }) },
  { name: 'prepare_private_transfer', description: 'Prepare an ephemeral local recipient for one explicitly selected private reader credential file. Only the absolute file path and nonsecret setup state are arguments. Does not read or return the credential. Requires user authorization for the selected file and destination.',
    inputSchema: object({ setup: object({ id: string, workspace: string, product_id: string, provider: { enum: ['app_store', 'google_play'] }, destination: string }), credential_file: string }) },
  { name: 'complete_private_transfer', description: 'Open the encrypted owner-authorized envelope in memory and upload the selected file directly to the configured InstallTally API over TLS. Never returns file content or capability. A successful save does not prove provider access or report imports.',
    inputSchema: object({ recipient_id: string, envelope: object({ version: { const: 1 }, key: string, nonce: string, ciphertext: string }) }) },
  { name: 'cancel_private_transfer', description: 'Discard an ephemeral local recipient. Does not remove existing remote connections or provider permissions.', inputSchema: object({ recipient_id: string }) },
  { name: 'bootstrap_apple_reports', description: 'Use an explicitly selected private local Admin credential manifest to read/reuse an ONGOING Analytics request for the selected app. Create only with explicit approve_create authorization. Admin key stays local; no browser or key upload. Returns safe request state.',
    inputSchema: object({ app_id: string, credential_manifest: string, approve_create: { type: 'boolean' } }) }
].map(tool => ({ ...tool, annotations: { readOnlyHint: ['check_plugin_version', 'inspect_google_context', 'list_google_reader_candidates'].includes(tool.name), destructiveHint: false, openWorldHint: !['cancel_private_transfer', 'inspect_google_context', 'prepare_apple_reader'].includes(tool.name) } }));

export async function serve() {
  const picker = createReaderPicker();
  const transfers = createTransfers({ apiOrigin: process.env.INSTALLTALLY_API_ORIGIN || 'https://api.installtally.com', consumeSelection: (id,provider) => picker.consume(id,provider) });
  for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    let message;
    try {
      if (Buffer.byteLength(line) > 65536) fail('request_size');
      message = JSON.parse(line);
      if (message.jsonrpc !== '2.0') fail('request');
      if (message.id === undefined) continue;
      let result;
      if (message.method === 'initialize') {
        if (!['2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'].includes(message.params?.protocolVersion)) fail('protocol');
        result = { protocolVersion: message.params.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: 'installtally-private', version: '0.1.9' } };
      } else if (message.method === 'ping') result = {};
      else if (message.method === 'tools/list') result = { tools };
      else if (message.method === 'tools/call') {
        const { name, arguments: args } = message.params || {};
        const tool = tools.find(tool => tool.name === name);
        if (!tool || !args || typeof args !== 'object' || Array.isArray(args)
          || Object.keys(args).sort().join(',') !== Object.keys(tool.inputSchema.properties).sort().join(',')) fail('arguments');
        let value;
        try {
          if (name === 'select_private_reader') value = await picker.select(args);
          if (name === 'prepare_selected_transfer') value = await transfers.prepareSelected(args);
          if (name === 'prepare_private_transfer') value = await transfers.prepare(args);
          if (name === 'complete_private_transfer') value = await transfers.complete(args);
          if (name === 'cancel_private_transfer') value = transfers.cancel(args);
          if (name === 'check_plugin_version') {
            try { value = await checkPluginVersion(await installedVersion()); }
            catch { value = { status: 'unknown', reason: 'installed_version_unavailable', installed_version: null, latest_version: null }; }
          }
          if (name === 'inspect_google_context') value = await inspectGoogleContext();
          if (name === 'list_google_reader_candidates') value = await listGoogleReaderCandidates(args);
          if (name === 'prepare_apple_reader') value = await prepareAppleReader(args);
          if (name === 'create_google_reader_key') value = await createGoogleReaderKey(args);
          if (name === 'bootstrap_apple_reports') {
            if (typeof args.approve_create !== 'boolean') fail('approval');
            value = await bootstrap({ appId: args.app_id, credential: await loadCredential(args.credential_manifest), approveCreate: args.approve_create });
          }
          result = { content: [{ type: 'text', text: JSON.stringify(value) }] };
        } catch (error) {
          // Only helper-defined codes are safe; never serialize provider errors or file paths.
          const text = error instanceof StoreAccessError ? JSON.stringify(storeAccessBlocker(error))
            : name === 'bootstrap_apple_reports' && error instanceof BootstrapError ? JSON.stringify({ error_code: error.code })
            : 'Private MCP operation did not complete. Check the selected private file, permission, setup status and authorization; secrets are never returned.';
          result = { isError: true, content: [{ type: 'text', text }] };
        }
      } else { process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id: message.id, error: { code: -32601, message: 'Method not found' } }) + '\n'); continue; }
      process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id: message.id, result }) + '\n');
    } catch {
      process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id: message?.id ?? null, error: { code: -32600, message: 'Invalid private MCP request' } }) + '\n');
    }
  }
}

if (process.argv[1] && await realpath(process.argv[1]).catch(() => '') === fileURLToPath(import.meta.url)) {
  try { await serve(); } catch { process.stderr.write('InstallTally private MCP failed to start. Check Node and the configured HTTPS API origin.\n'); process.exitCode = 1; }
}
