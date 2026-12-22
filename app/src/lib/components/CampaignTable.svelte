<script>
  /** @type {{table:ReturnType<typeof import('#lib/campaign-links.js').campaignTable>, base:string, filtered:boolean, canEdit:boolean, children?:import('svelte').Snippet}} */
  let { table, base, filtered, canEdit, children } = $props();
  const count = (/** @type {any[]} */ items, /** @type {string} */ kind = '') => `${items.length}${kind} ${items.length === 1 ? 'link' : 'links'}`;
</script>
{#snippet value(/** @type {string|null} */ text)}
  {#if text === null}<span class="unknown" aria-hidden="true">–</span><span class="sr-only">Unknown</span>{:else if ['Waiting', 'Not listed', 'No report'].includes(text)}<span class="unknown">{text}</span>{:else}{text}{/if}
{/snippet}
{#snippet list(/** @type {import('#lib/campaign-links.js').Item[]} */ items)}
  <ul class="link-list">{#each items as item (item.id)}<li><a href={`${base}/links/${item.id}`}>{item.title}</a><span>{item.place}</span><span>created {item.created}</span></li>{/each}</ul>
{/snippet}

{#if table.rows.length}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
  <div class="table-scroll" role="region" aria-label="Campaign results" tabindex="0">
    <!-- svelte-ignore a11y_no_redundant_roles (Phones show the rows as blocks, which would drop the native table roles.) -->
    <table class="campaigns" role="table">
      <thead role="rowgroup"><tr role="row"><th role="columnheader">Campaign</th><th role="columnheader">Platform</th><th class="numeric" role="columnheader">Ad spend</th><th class="numeric" role="columnheader">Installs</th><th class="numeric" role="columnheader">CPI</th><th class="numeric" role="columnheader">ROAS</th></tr></thead>
      <tbody role="rowgroup">{#each table.rows as row (row.key)}<tr role="row">
        <td class="campaign" role="cell"><a href={`${base}/links/${row.id}`}>{row.title}</a><small>{row.place}{row.ads ? ` · ads ${row.ads}` : ''}{row.archived ? ' · archived' : ''}</small></td>
        <td class="platform" role="cell">{row.platform}</td>
        <td class="numeric" role="cell" data-label="Ad spend">{@render value(row.spend)}</td>
        <td class="numeric" role="cell" data-label="Installs">{@render value(row.installs)}{#if row.expected ?? row.detail}<small>{row.expected ?? row.detail}</small>{/if}</td>
        <td class="numeric" role="cell" data-label="CPI">{@render value(row.cpi)}</td>
        <td class="numeric" role="cell" data-label="ROAS">{@render value(row.roas)}</td>
      </tr>{/each}</tbody>
    </table>
  </div>
  {#if table.notes.length}<dl class="notes">{#each table.notes as note}<div><dt>{note.term}</dt><dd>{note.text}{#if note.action && canEdit}{' '}<a href={`${base}/${note.page}`}>{note.action}</a>{/if}</dd></div>{/each}</dl>{/if}
{:else if !table.idle.length}<p class="muted">{filtered ? 'No ad spend or installs for your links on these dates.' : 'No campaign links yet.'}</p>{/if}
<div class="more">
  {#if table.idle.length}
    <details open={!table.rows.length}><summary>{count(table.idle)} with no ads or installs {filtered ? 'on these dates' : 'yet'}</summary>
      {#if table.rows.length && !filtered}<p class="small muted">{canEdit ? 'If you do not use a link anywhere, open it and archive it.' : 'No ad spend and no installs so far.'}</p>{/if}
      {@render list(table.idle)}
    </details>
  {/if}
  {#if table.test.length}<details><summary>{count(table.test, ' test')}</summary><p class="small muted">Test links are left out of reports.</p>{@render list(table.test)}</details>{/if}
  {#if table.archived.length}<details><summary>{count(table.archived, ' archived')}</summary>{@render list(table.archived)}</details>{/if}
  {@render children?.()}
</div>

<style>
  .campaigns { font-size: 14px; }
  .campaigns th { font-size: 12px; }
  .campaigns td { vertical-align: top; padding-block: 14px; font-variant-numeric: tabular-nums; }
  .campaign { min-width: 220px; }
  .campaign a { font-weight: 650; overflow-wrap: anywhere; }
  .campaigns small { font-size: 12px; }
  .unknown { color: var(--muted); }
  .notes { display: grid; gap: 8px; margin: 18px 0 0; font-size: 13px; line-height: 1.5; }
  .notes div { display: grid; grid-template-columns: 92px minmax(0, 68ch); gap: 16px; }
  .notes dt { font-weight: 650; }
  .notes dd { margin: 0; color: var(--muted); }
  .more { margin-top: 26px; border-top: 1px solid var(--line); }
  .more > :global(details) { margin: 0; padding: 0; border: 0; border-bottom: 1px solid var(--line); }
  .more > :global(details > summary) { cursor: pointer; padding: 14px 0; margin: 0; font-size: 13px; font-weight: 650; }
  .more > :global(details[open]) { padding-bottom: 20px; }
  .more p { margin: 0 0 4px; max-width: 70ch; }
  .link-list { list-style: none; margin: 8px 0 0; padding: 0; font-size: 13px; }
  .link-list li { display: grid; grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr) 150px; gap: 4px 20px; padding: 10px 0; border-top: 1px solid var(--line); }
  .link-list li:first-child { border-top: 0; }
  .link-list a { overflow-wrap: anywhere; }
  .link-list span { color: var(--muted); }
  @media (max-width: 700px) {
    .campaigns thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
    .campaigns, .campaigns tbody { display: block; }
    .campaigns tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; padding: 16px; border-top: 1px solid var(--line); }
    .campaigns tr:first-child { border-top: 0; }
    .campaigns td { display: block; padding: 0; border: 0; text-align: left; }
    .campaigns td.campaign { grid-column: 1 / -1; min-width: 0; padding-right: 72px; }
    .campaigns td.platform { grid-row: 1; grid-column: 2; justify-self: end; }
    .campaigns td.campaign { grid-row: 1; }
    .campaigns td[data-label]::before { content: attr(data-label); display: block; color: var(--muted); font-size: 12px; margin-bottom: 2px; }
    .notes div { grid-template-columns: 1fr; gap: 0; }
    .link-list li { grid-template-columns: 1fr; }
  }
</style>
