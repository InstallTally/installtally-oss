<script>
  /** @type {{items:Array<{id:string,title:string,state:string,label:string,detail:string,href?:string|null,action?:string}>,refresh?:string}} */
  let { items, refresh = '/' } = $props();
</script>
<section class="setup-status" aria-label="Setup status">
  <div class="section-heading"><div><p class="eyebrow">Your next step</p><h2>Setup status</h2><p class="small muted">Based on saved access, configuration and imported reports. Updated when this page loads.</p></div><a class="secondary" href={refresh}>Refresh status</a></div>
  <ol class="setup-status-list">
    {#each items as item}
      <li data-setup-step={item.id} data-state={item.state}>
        <span class="setup-marker" aria-hidden="true">{['complete', 'authorized', 'link_ready', 'report_received'].includes(item.state) ? '✓' : ['needs_attention', 'needs_apple_token'].includes(item.state) ? '!' : '·'}</span>
        <div class="setup-status-content"><p class="small muted">{item.title}</p><h3>{item.label}</h3><p class="small">{item.detail}</p></div>
        {#if item.href && item.action}<a class="setup-next" href={item.href}>{item.action} <span aria-hidden="true">→</span></a>{:else if item.action}<span class="small muted setup-next">{item.action}</span>{/if}
      </li>
    {/each}
  </ol>
</section>
