/** Native private intake. File paths and key material stay inside the companion. */
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { createPrivateKey, randomBytes } from 'node:crypto';
import { realpath } from 'node:fs/promises';
import { dirname } from 'node:path';
import { privateFile, outsideVersionControl } from './store-access.mjs';

const run = promisify(execFile);
const fail = () => { throw new Error('Private reader selection could not be completed. Check file type, owner-only permissions and provider metadata.'); };
async function nativeChoose() {
  if (process.platform !== 'darwin') return undefined;
  try {
    const { stdout } = await run('/usr/bin/osascript', ['-e', 'POSIX path of (choose file with prompt "Choose your private InstallTally report reader. Its contents will not enter chat.")'], { timeout: 120000, maxBuffer: 8192 });
    return stdout.trim();
  } catch (error) {
    if (String(error.stderr).includes('(-128)')) return null;
    fail();
  }
}

export function createReaderPicker({ chooseFile = nativeChoose, clock = () => Math.floor(Date.now()/1000) } = {}) {
  const selections = new Map();
  const prune = () => { for (const [id, value] of selections) if (value.expires_at <= clock()) selections.delete(id); };
  return {
    async select({provider, issuer_id = '', key_id = '', acknowledge_sales_reader = false}) {
      prune();
      if (!['app_store','google_play'].includes(provider) || selections.size >= 8) fail();
      if (provider === 'app_store' && (!/^[a-fA-F0-9-]{36}$/.test(issuer_id) || !/^[A-Z0-9]{10}$/.test(key_id) || acknowledge_sales_reader !== true)) fail();
      const path = await chooseFile();
      if (path === undefined) return {state:'unavailable',reason:'native_picker_unavailable'};
      if (path === null) return {state:'cancelled'};
      let credentials, metadata;
      try {
        await outsideVersionControl(dirname(path));
        await outsideVersionControl(dirname(await realpath(path)));
        const raw = await privateFile(path);
        if (provider === 'app_store') {
          const key = createPrivateKey(raw);
          if (key.asymmetricKeyType !== 'ec' || key.asymmetricKeyDetails.namedCurve !== 'prime256v1') fail();
          credentials = {issuer_id,key_id,private_key:raw};
          metadata = {issuer_id,key_id,role_evidence:'owner_confirmed'};
        } else {
          const parsed = JSON.parse(raw), key = createPrivateKey(parsed.private_key);
          if (parsed.type !== 'service_account' || parsed.token_uri !== 'https://oauth2.googleapis.com/token'
            || !/^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+\.iam\.gserviceaccount\.com$/.test(parsed.client_email)
            || key.asymmetricKeyType !== 'rsa') fail();
          credentials = {type:parsed.type,client_email:parsed.client_email,private_key:parsed.private_key,token_uri:parsed.token_uri};
          metadata = {reader_email:parsed.client_email};
        }
      } catch { fail(); }
      const selection_id = randomBytes(32).toString('base64url'), expires_at = clock()+300;
      selections.set(selection_id,{provider,credentials,expires_at});
      setTimeout(() => selections.delete(selection_id), 300000).unref();
      return {state:'selected',selection_id,expires_at,provider,...metadata,provider_access_verified:false,transfer_authorized:false};
    },
    consume(selection_id,provider) {
      prune(); const selection=selections.get(selection_id);
      if (!selection || selection.provider !== provider) fail();
      selections.delete(selection_id);
      return selection.credentials;
    }
  };
}
