<script>
  import { connectionLine } from '#lib/connections.js';
  /** @type {{connections:import('#lib/connections.js').Connection[], base:string, canConnect:boolean, app:string}} */
  let { connections, base, canConnect, app } = $props();
</script>
<ul class="connections" aria-label={`Data sources of ${app}`}>
  {#each connections as connection (connection.provider)}
    {@const line = connectionLine(connection, { base, canConnect })}
    <li data-connection={connection.provider} data-tone={line.tone}>
      <span class="connection-name">{line.name}</span>
      <span class="connection-state"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">{#if line.tone === 'ok'}<circle cx="8" cy="8" r="7.25" /><path d="M4.8 8.3l2.2 2.2 4.2-4.7" />{:else if line.tone === 'attention'}<path d="M8 1.4l6.9 12.4H1.1z" /><path d="M8 6v3.6M8 11.7v.1" />{:else if line.tone === 'waiting'}<circle cx="8" cy="8" r="7.25" /><path d="M8 4v4.2l2.7 1.6" />{:else}<circle cx="8" cy="8" r="7.25" stroke-dasharray="2.6 2.6" />{/if}</svg><strong>{line.label}</strong></span>
      {#if line.detail}<span class="connection-detail">{line.detail}</span>{/if}
      {#if line.action}<a href={line.action.href}>{line.action.label}<span class="sr-only"> {line.name} for {app}</span></a>{/if}
    </li>
  {/each}
</ul>
