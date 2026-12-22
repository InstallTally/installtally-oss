<script>
  import McpSetup from '#lib/components/McpSetup.svelte';
  import SetupStatus from '#lib/components/SetupStatus.svelte';
  import Connections from '#lib/components/Connections.svelte';
  import { withAnalytics } from '#lib/connections.js';
  let { data, form } = $props();
  const contact = $derived(data.me.contact);
  const aiText = $derived(/** @type {Record<string,string>} */ ({
    authorized: 'An AI assistant you approved can read and change your apps and links.',
    read_only: 'An AI assistant you approved can read your reports but cannot change anything.',
    pending: 'An AI assistant is waiting for you to finish signing in.',
    not_connected: 'Nothing is connected. Connect Claude, Codex or another AI assistant to ask about your reports or to add another mobile app.'
  })[data.ai.state] ?? 'AI access could not be checked. Refresh this page to try again.');
  const aiConnected = $derived(['authorized', 'read_only'].includes(data.ai.state));
</script>
<svelte:head><title>{data.apps ? 'Your apps' : 'Workspaces'} · InstallTally</title></svelte:head>
{#if data.apps}<div class="page-heading"><div><h1>Your apps</h1><p>Each app’s data sources and the last day they cover.</p></div></div>
{:else}<div class="page-heading"><div><p class="eyebrow">Your account</p><h1>{data.me.workspaces.length ? 'Your workspaces' : 'Your app. Your agent. Ready.'}</h1><p>Free app acquisition measurement. No attribution SDK.</p></div><span class="tag">Free, always</span></div>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#snippet newsForm(/** @type {boolean} */ granted, /** @type {string} */ label, /** @type {string} */ style)}<form method="POST" action="?/news"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="granted" value={String(granted)} /><button class={style}>{label}</button></form>{/snippet}
{#if data.me.workspaces.length && contact.email && contact.news === null}<section class="news-choice" aria-labelledby="news-title"><div><h2 id="news-title">Get news by email?</h2><p>{contact.news_wording}</p><p class="small muted">News goes to {contact.email}.</p></div><div class="news-actions">{@render newsForm(true, 'Yes, email me news', 'button')}{@render newsForm(false, 'No, thanks', 'secondary')}</div></section>{/if}
{#snippet agentSetup()}<McpSetup mcpUrl={data.mcpUrl} client={data.client} platform={data.platform ?? 'auto'} workspace={data.selectedWorkspace} authorized={data.aiAuthorized} />{/snippet}
{#if data.apps}
{#each data.apps as workspace (workspace.id)}
<section class="app-group" aria-label={`Workspace ${workspace.name}`}>
  <p class="app-group-heading"><span>Workspace <strong>{workspace.name}</strong></span><span class="app-group-links">{#if workspace.role !== 'viewer'}<a href={`/workspaces/${workspace.id}#add-app`}>Add an app</a>{/if}<a href={`/workspaces/${workspace.id}`}>{workspace.role === 'viewer' ? 'Open workspace' : 'Manage workspace'}</a></span></p>
  {#each workspace.products as product (product.id)}
    {@const base = `/workspaces/${workspace.id}/products/${product.id}`}
    <article class="app-overview">
      <header><span class="app-icon" aria-hidden="true">{product.name.slice(0,1)}</span><div><h2><a href={base}>{product.name}</a></h2><p class="small muted">{product.links ? `${product.links} ${product.links === 1 ? 'campaign link' : 'campaign links'}` : 'No campaign links yet'}</p></div><a class="button" href={base}>Open report<span class="sr-only"> for {product.name}</span></a></header>
      <Connections connections={withAnalytics(product.connections, workspace.role === 'owner' && Boolean(data.me.capabilities?.google_analytics_connections))} {base} app={product.name} canConnect={workspace.role === 'owner'} />
    </article>
  {:else}<p class="app-none">No apps here yet.</p>{/each}
</section>
{/each}
<section class="ai-access" aria-labelledby="ai-title"><div><h2 id="ai-title">AI access</h2><p>{aiText}</p></div>{#if aiConnected}<a class="secondary" href="/connections">Review access</a>{/if}</section>
<details class="agent-details" open={data.setupOpen}><summary>{aiConnected ? 'Add a mobile app with your AI assistant' : 'Connect an AI assistant'}</summary>{@render agentSetup()}</details>
{:else}
<SetupStatus items={data.setup} refresh={data.selectedWorkspace ? `/?workspace=${data.selectedWorkspace.id}` : '/'} />
{@render agentSetup()}
{#if data.me.workspaces.length}<section id="your-workspaces" aria-label="Workspaces" class="workspace-list"><h2>Your workspaces</h2>{#each data.me.workspaces as workspace}<a class="workspace-row" href={`/workspaces/${workspace.id}`}><div><span class="app-icon" aria-hidden="true">{workspace.name.slice(0,1)}</span><span><strong>{workspace.name}</strong><small>{workspace.role}</small></span></div><span aria-hidden="true">→</span></a>{/each}</section>{/if}
{/if}
<details class="manual-setup" open={Boolean(form?.message)}><summary>{data.apps ? 'Create another workspace' : 'I prefer to do it manually, like a caveman 🦴'}</summary><div class="form-panel"><p class="eyebrow">Manual setup</p><h2>Create a workspace</h2><p class="small muted">A workspace keeps your team’s apps, links and reports together. You can add both iOS and Android destinations to the same app.</p><form method="POST" action="?/createWorkspace" class="stack"><input type="hidden" name="_csrf" value={data.csrf} /><label>Workspace name<input name="name" required maxlength="200" placeholder="Your studio or team" autocomplete="organization" /></label><button class="button">Create workspace <span aria-hidden="true">→</span></button></form><p class="small muted">You’ll be the owner. You can connect MCP at any time.</p></div></details>
<details class="account-details"><summary>Account and sessions</summary>
  {#if contact.email}<p class="small">Your email address: <strong>{contact.email}</strong></p><p class="small muted">It comes from your Google account. We use it for messages about your account, such as a change to our terms or a blocked link.</p>
    <div class="news-setting"><p class="small">{contact.news ? 'News by email is on.' : 'News by email is off.'} {#if !contact.news}<span class="muted">{contact.news_wording}</span>{/if}</p>{@render newsForm(!contact.news, contact.news ? 'Turn off news' : 'Turn on news', 'secondary')}</div>
  {:else}<p class="small">We do not have your email address yet. Google shares it the next time you sign in. To add it now, sign out and sign in again.</p>{/if}
  <p class="small">Your account ID: <code>{data.me.account.id}</code></p><p class="small muted">Share this ID with a workspace owner when requesting access.</p><form action="/auth/logout" method="POST"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="all" value="true" /><button class="secondary">Sign out all sessions</button></form></details>
