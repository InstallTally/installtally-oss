<script>
  import Seo from '#lib/Seo.svelte';
  import SampleReport from '#lib/SampleReport.svelte';
  const schema = {
    '@context': 'https://schema.org', '@type': 'SoftwareApplication', name: 'InstallTally',
    url: __SITE_ORIGIN__ + '/', applicationCategory: 'DeveloperApplication', operatingSystem: 'Web',
    description: 'Free, privacy-first app acquisition measurement using aggregate reports, with MCP and REST API access. No attribution SDK in the default setup.',
    offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD', url: __SITE_ORIGIN__ + '/pricing/' }
  };
</script>

<Seo title="Free app install measurement, without an SDK" description="Measure app acquisition with aggregate store reports and shared campaign links. Completely free, privacy-first, and built for Codex, Claude and the REST API." schema={schema} />
<section class="hero wrap">
  <p class="eyebrow hero-label"><span class="status-dot" aria-hidden="true"></span> Built for your next app</p>
  <h1>Measure app installs.<br /><span>Skip the SDK.</span></h1>
  <p class="hero-description">Free, open-source app attribution.<br class="desktop-break" /> Shared campaign links. Aggregate reports. No tracking people.</p>
  <div class="hero-actions"><a class="button" href="https://app.installtally.com/login">Get started free <span aria-hidden="true">↗</span></a><a class="text-link" href="/demo/">See a sample report <span aria-hidden="true">→</span></a></div>
  <p class="hero-footnote"><a href="https://github.com/InstallTally/installtally-oss">Open source on GitHub</a> <span aria-hidden="true">·</span> No app update required <span aria-hidden="true">·</span> <a href="/docs/mcp/">MCP</a> + <a href="/docs/api/">API</a></p>
  <div class="hero-report"><SampleReport /></div>
  <p class="report-caption">Installation counts come from provider reports, not link clicks. <a href="/docs/measurement/">Know what you’re measuring →</a></p>
</section>

<section class="workflow-section wrap section-space">
  <div class="section-intro"><p class="eyebrow">A smaller integration. A clearer picture.</p><h2>Your app stays your app.</h2><p>Bring the evidence together without putting another attribution SDK into your release.</p></div>
  <div class="steps"><article><span class="step-number">01 / REGISTER</span><h3>Start with your store link.</h3><p>Add your app’s real store destinations. Your agent can read them from your project and create a product through MCP.</p></article><article><span class="step-number">02 / SHARE</span><h3>Give each campaign a link.</h3><p>Send people to the right store with shared campaign tags. Everyone using the same link gets the same campaign value.</p></article><article><span class="step-number">03 / MEASURE</span><h3>Read the store’s report.</h3><p>Connect authorized store report access, or import supported aggregate acquisition rows. Then check whether your campaign appears in a source-labelled report, with its reporting dates and any missing data. A working link alone does not show installs.</p></article></div>
  <a class="text-link" href="/how-it-works/">How the measurement works <span aria-hidden="true">→</span></a>
</section>

<section class="privacy-section">
  <div class="wrap privacy-grid">
    <div><p class="eyebrow">Privacy is the starting point</p><h2>Measure the campaign.<br /><span>Leave people out of it.</span></h2><p>The default model uses aggregate outcomes and shared links. Your measurement shouldn’t need a profile of the person behind every install.</p><a class="text-link" href="/privacy/">Read the privacy approach <span aria-hidden="true">→</span></a></div>
    <dl class="privacy-list"><div><dt>No attribution SDK</dt><dd>No measurement code added to your app.</dd></div><div><dt>No per-click identifiers</dt><dd>Shared campaign tags, without individual click records.</dd></div><div><dt>No invented certainty</dt><dd>Missing data stays missing. Clicks stay clicks.</dd></div></dl>
  </div>
</section>

<section id="open-source" class="source-section wrap section-space">
  <div>
    <p class="eyebrow">Open source</p>
    <h2>Don’t take our word for it.<br />Read the code.</h2>
    <p>See how InstallTally counts installs, calculates cost per install and hides small groups to protect privacy.</p>
    <a class="button" href="https://github.com/InstallTally/installtally-oss">View on GitHub <span aria-hidden="true">↗</span></a>
  </div>
  <ul>
    <li><a href="https://github.com/InstallTally/installtally-oss/tree/main/src/fpmeasure">Backend <code>src/fpmeasure/</code></a></li>
    <li><a href="https://github.com/InstallTally/installtally-oss/tree/main/app/src">Dashboard <code>app/src/</code></a></li>
    <li><a href="https://github.com/InstallTally/installtally-oss/blob/main/src/fpmeasure/metrics.py">Attribution logic <code>metrics.py</code></a></li>
    <li><a href="https://github.com/InstallTally/installtally-oss/blob/main/LICENSE">License <code>AGPL-3.0</code></a></li>
  </ul>
</section>

<section class="agent-section wrap section-space">
  <div><p class="eyebrow">Built for the way you ship</p><h2>Your agent can<br />do the setup.</h2><p>Register an app, create a campaign link and ask about acquisition data from the same conversation where you build.</p><p><a href="https://app.installtally.com/login">Open the customer panel</a> and sign in with Google. Google Play and App Store reports import daily once you connect report access. Existing workspace bearer connections remain available.</p><div class="agent-links"><a href="/docs/codex/" class="text-link">Connect Codex ↗</a><a href="/docs/claude/" class="text-link">Connect Claude ↗</a></div><a class="small muted" href="/docs/api/">Prefer code? See the REST API →</a></div>
  <div class="agent-example"><div class="terminal-heading"><span>InstallTally / MCP</span><span class="small">Example workflow</span></div><p class="agent-prompt">“Set up measurement for this app.<br />Keep it aggregate. Don’t add an SDK.”</p><ol><li><code>list_products</code><span>Find the app’s workspace record</span></li><li><code>create_link</code><span>Create a shared campaign link</span></li><li><code>get_report</code><span>Read the evidence and missing sources</span></li></ol><div class="terminal-footer">Your agent uses the same data as the API.</div></div>
</section>

<section class="faq-section wrap section-space">
  <div><p class="eyebrow">Before you connect</p><h2>Good questions.<br />Straight answers.</h2><p>Know what InstallTally can measure<br class="desktop-break" /> before you send your first campaign.</p></div>
  <div class="faq-list">
    <details><summary>Is InstallTally really completely free?</summary><p>Yes. InstallTally has no paid tier, subscription or per-install charge. Your AI assistant and store-provider accounts may have their own costs. <a href="/pricing/">See free pricing.</a></p></details>
    <details><summary>How do you measure installs without an SDK?</summary><p>Use shared campaign links and import aggregate acquisition reports from a supported source. The store provides the outcome; InstallTally organizes the evidence. Creating a link alone cannot prove an install. <a href="/guides/measure-app-installs-without-sdk/">Read the guide.</a></p></details>
    <details><summary>Can I connect a brand-new app?</summary><p>You can register its store destinations and prepare links. Installation measurement needs actual provider data, and store reports can have delays and minimum thresholds. A new app may have no eligible data yet. <a href="/guides/why-app-install-data-is-missing/">Check why data is missing.</a></p></details>
    <details><summary>Can I use Facebook and Instagram campaign reports?</summary><p>Yes, for costs. Connect your ad account with a read-only token and InstallTally imports daily spend and link clicks for the ads that use your links. Cost per install appears once the store report lists that campaign. That has not happened for an InstallTally link yet, and small campaigns may stay hidden. InstallTally cannot change your ads and sends no conversion events to Meta. <a href="/docs/meta-ads/">Read the Meta Ads guide.</a></p></details>
    <details><summary>Are Google Play and App Store reports imported automatically?</summary><p>Yes. Save a Google Play service account or an App Store key once, and InstallTally imports new reports every day. The stores publish them a few days late. So far this has run for one live app. <a href="/docs/data-sources/">See current data sources.</a></p></details>
    <details><summary>Can anyone create a workspace today?</summary><p>Yes. <a href="https://app.installtally.com/login">Create a free workspace with Google sign-in</a>, during MCP authorization or in the panel. The <a href="/docs/quickstart/">quickstart</a> explains setup and what is still being verified.</p></details>
  </div>
</section>

<section class="closing-section wrap"><p class="eyebrow">Keep your app light. Keep your data useful.</p><h2>Build the app.<br />Understand the growth.</h2><a class="button" href="https://app.installtally.com/login">Get started free <span aria-hidden="true">↗</span></a><p class="small muted">No attribution SDK. No per-install bill.</p></section>

