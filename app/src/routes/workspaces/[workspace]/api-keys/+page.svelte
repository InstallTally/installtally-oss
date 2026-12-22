<script>
  let { data, form } = $props();
  /** @type {Record<string,string>} */
  const statuses = { expired: 'Expired', revoked: 'Revoked' };
  const active = $derived(data.keys.filter((/** @type {any} */ key) => key.status === 'active'));
  const ended = $derived(data.keys.filter((/** @type {any} */ key) => key.status !== 'active'));
  /** @param {number} timestamp */
  function date(timestamp) { return new Date(timestamp * 1000).toISOString().slice(0, 10); }
</script>
<svelte:head><title>API keys · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href="/">Workspaces</a><span aria-hidden="true">/</span><a href={`/workspaces/${data.workspace.id}`}>{data.workspace.name}</a><span aria-hidden="true">/</span><span>API keys</span></nav>
<div class="page-heading"><div><h1>API keys</h1><p>A key lets your own script read or change the data of every app in this workspace, through the {#if data.website}<a href={`${data.website}/docs/api/`}>REST API</a>{:else}REST API{/if}. AI assistants do not need one: you connect them by signing in with Google.</p></div></div>
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if form?.created}
  <section class="form-panel new-key" aria-labelledby="new-key-title">
    <h2 id="new-key-title">Copy the key “{form.created.name}” now</h2>
    <p class="small">It will not be shown again. Save it in a password manager. Do not put it in app code, a link, a repository or a spreadsheet you share. If you lose it, revoke it and create a new one.</p>
    <label>New API key<input class="url-field" readonly spellcheck="false" autocomplete="off" value={form.created.key} /></label>
    <a class="secondary" href={`/workspaces/${data.workspace.id}/api-keys`}>I have saved the key</a>
  </section>
{/if}
<div class="split-layout">
  <section aria-label="Active keys">
    {#each active as key}
      <article class="connection-row">
        <h2>{key.name}</h2>
        <dl class="connection-details key-details">
          <div><dt>Access</dt><dd>{key.access === 'write' ? 'Read and change data' : 'Read only'}</dd></div>
          <div><dt>Key ends in</dt><dd><code>{key.hint}</code></dd></div>
          <div><dt>Created (UTC)</dt><dd>{date(key.created_at)}</dd></div>
          <div><dt>Expires (UTC)</dt><dd>{date(key.expires_at)}</dd></div>
        </dl>
        <details><summary>Revoke this key</summary><p class="small muted">Anything that uses it stops working at once. You cannot undo this.</p><form method="POST" action="?/revoke"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="key_id" value={key.id} /><button class="secondary">Revoke “{key.name}”</button></form></details>
      </article>
    {:else}
      <div class="empty-state compact"><h2>{ended.length ? 'No active API keys' : 'No API keys yet'}</h2><p>Create one when a script, a spreadsheet or your own dashboard needs data from InstallTally.</p></div>
    {/each}
    {#if ended.length}<details class="ended-keys"><summary>Expired and revoked keys ({ended.length})</summary><ul>{#each ended as key}<li>{key.name} <span class="muted">· {statuses[key.status] ?? 'Unavailable'} · ended in <code>{key.hint}</code></span></li>{/each}</ul></details>{/if}
  </section>
  <aside class="form-panel"><h2>Create a key</h2><form method="POST" action="?/create" class="stack"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="request_id" value={data.requestId} />
    <label>Name<input name="name" maxlength="80" required placeholder="Nightly export" autocomplete="off" /><small>Say where you will use it, so you know which key to revoke.</small></label>
    <label>Access<select name="access"><option value="read">Read only</option><option value="write">Read and change data</option></select><small>To pull reports, choose Read only.</small></label>
    <button class="button">Create key</button></form><p class="small muted">A key works for one year, then stops. Create a new one before that date. A workspace can have 10 active keys.</p><p class="small muted">The key depends on your account. If you leave the workspace, it stops working. If you become a viewer, it can only read.</p></aside>
</div>
