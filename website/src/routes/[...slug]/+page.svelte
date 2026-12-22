<script>
  import Seo from '#lib/Seo.svelte';
  import { documents } from '#lib/catalog.js';
  let { data } = $props();
  const doc = $derived(data.document);
  const Content = $derived(doc.component);
  const technical = $derived(doc.section === 'docs' || doc.section === 'guides');
</script>

{#snippet documentationNavigation()}
  <nav aria-label="Documentation">
    <p class="eyebrow">Documentation</p>
    {#each documents.filter((item) => item.section === 'docs') as item}
      <a href={item.path} aria-current={item.slug === doc.slug ? 'page' : undefined}>{item.title}</a>
    {/each}
    <p class="eyebrow guides-label">Field guides</p>
    {#each documents.filter((item) => item.section === 'guides') as item}
      <a href={item.path} aria-current={item.slug === doc.slug ? 'page' : undefined}>{item.title}</a>
    {/each}
  </nav>
{/snippet}

<Seo title={doc.title} description={doc.description} path={doc.path} markdown={true} />
<div class:document-layout={technical} class="wrap content-wrap">
  {#if technical}
    <aside class="docs-sidebar">
      <div class="docs-desktop">{@render documentationNavigation()}</div>
      <details class="docs-mobile-menu">
        <summary>Documentation and guides</summary>
        {@render documentationNavigation()}
      </details>
    </aside>
  {/if}
  <article class="prose" class:standalone={!technical}>
    <header class="article-heading">
      <p class="eyebrow">{doc.section === 'legal' ? 'Legal' : doc.section === 'guides' ? 'The measurement field guide' : technical ? 'Build with InstallTally' : 'The InstallTally approach'}</p>
      <h1>{doc.title}</h1>
      <p class="article-description">{doc.description}</p>
      <a class="text-link small" href={doc.path.slice(0, -1) + '.md'}>Read as Markdown <span aria-hidden="true">↗</span></a>
    </header>
    <Content />
    {#if doc.section !== 'legal'}<div class="article-end"><p>Build from the evidence.</p><a href="/docs/quickstart/" class="text-link">Get started with InstallTally <span aria-hidden="true">→</span></a></div>{/if}
  </article>
</div>

