<script>
  let { data, form } = $props();
  /** @type {Record<string,string>} */
  const statuses = { active: 'Active', pending: 'Waiting for client', revoked: 'Revoked', expired: 'Expired' };
  /** @param {string[]} scopes */
  function access(scopes) { return scopes.includes('fpmeasure:write') ? 'Read and change data' : scopes.includes('fpmeasure:read') ? 'Read only' : 'No current access'; }
  /** Workspaces you could still add. @param {{status:string,workspaces:Array<{id:string}>}} grant */
  function others(grant) { return grant.status === 'active' ? data.workspaces.filter((/** @type {{id:string}} */ item) => !grant.workspaces.some(used => used.id === item.id)) : []; }
  /** @param {number} timestamp */
  function date(timestamp) { return new Date(timestamp * 1000).toISOString().slice(0, 10); }
</script>
<svelte:head><title>AI connections · InstallTally</title></svelte:head>
<div class="page-heading"><div><p class="eyebrow">Your account</p><h1>AI connections</h1><p>See which workspaces each client can use, change them or revoke its access.</p>{#if data.email}<p class="small">You are signed in as {data.email}.</p>{/if}</div></div>
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{:else if data.step}<p class={data.step.ok ? 'notice' : 'notice error'} role={data.step.ok ? 'status' : 'alert'}>{data.step.message}</p>{/if}
{#if !data.enabled}
  <section class="empty-state"><h2>OAuth connections are not enabled yet</h2><p>This server currently uses provisioned MCP access. OAuth connections will appear here once setup is complete.</p></section>
{:else if data.grants.length === 0}
  <section class="empty-state"><h2>No AI connections on this account</h2><p>If you connected Claude or another client with a different Google account, add that account below. To connect a new client, start in the client itself.</p></section>
{:else}
  <div class="connections-list">
    {#each data.grants as grant}
      <article class="connection-row">
        <div class="connection-heading"><h2>{grant.client_name}</h2><span class="tag">{statuses[grant.status] ?? 'Unavailable'}</span></div>
        <p class="small muted"><code>{grant.client_id}</code></p>
        <dl class="connection-details">
          <div><dt>Originally allowed</dt><dd>{access(grant.scopes)}</dd></div>
          <div><dt>Current access</dt><dd>{access(grant.effective_scopes)}</dd></div>
          <div><dt>Authorized / expires (UTC)</dt><dd>{date(grant.created_at)} / {date(grant.expires_at)}</dd></div>
        </dl>
        <section class="connection-workspaces" aria-label={`Workspaces ${grant.client_name} can use`}>
          <h3>{grant.workspaces.length === 1 ? 'Workspace' : 'Workspaces'}</h3>
          <ul>
            {#each grant.workspaces as workspace}
              <li>
                <span>{workspace.name ?? 'A workspace you can no longer open'}</span>
                {#if workspace.role}<span class="tag">{workspace.role}</span>{/if}
                {#if grant.status === 'active' && grant.workspaces.length > 1}
                  <form method="POST" action="?/removeWorkspace"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="grant_id" value={grant.id} /><input type="hidden" name="workspace_id" value={workspace.id} /><button class="text-button" aria-label={`Remove ${workspace.name} from ${grant.client_name}`}>Remove</button></form>
                {/if}
              </li>
            {/each}
          </ul>
          {#if others(grant).length > 0}
            <form method="POST" action="?/addWorkspace" class="add-workspace"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="grant_id" value={grant.id} /><label>Add a workspace<select name="workspace_id" required>{#each others(grant) as workspace}<option value={workspace.id}>{workspace.name}</option>{/each}</select></label><button class="secondary">Add</button></form>
          {/if}
        </section>
        {#if ['active', 'pending'].includes(grant.status)}
          <form method="POST" action="?/revoke"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="grant_id" value={grant.id} /><button class="secondary" aria-label={`Revoke access for ${grant.client_name}`}>Revoke access</button></form>
        {/if}
      </article>
    {/each}
  </div>
  <p class="small muted subsection">Your role in each workspace limits what the client can do there. Revoking a connection invalidates its access and refresh tokens.</p>
{/if}
{#if data.enabled}<section class="other-account">
  <h2>Another Google account</h2>
  <p>Do you also use InstallTally with another Google account? Add it to use the workspaces of both together, here and in your AI clients. You choose what to share in the next step, and you stay signed in to this account.</p>
  <form method="POST" action="?/otherAccount"><input type="hidden" name="_csrf" value={data.csrf} /><button class="secondary">Add another Google account</button></form>
</section>{/if}
