<script>
  import fixture from '../../static/examples/first-report.json';
  const acquisitions = fixture.rows.reduce((total, row) => total + row.installs, 0);
  const after = {
    ...fixture.after_import,
    aggregate_outcomes: fixture.rows.map(row => ({ ...row, source: fixture.source }))
  };
</script>

<section class="demo-walkthrough" aria-labelledby="walkthrough-title">
  <p class="eyebrow">Guided example · Synthetic data</p>
  <h2 id="walkthrough-title">From a new app to a first report</h2>
  <p class="walkthrough-intro">The same fictional app and rows power the report above and this checked example. Follow the aggregate import path; creating a link alone does not produce acquisition evidence.</p>
  <p class="small muted">You can create a free workspace by signing in with Google. This example does not sign you in, fetch a store report or change an ad.</p>

  <ol class="walkthrough-steps">
    <li>
      <div class="walkthrough-number" aria-hidden="true">01</div>
      <div><h3>Choose the correct app</h3><p>Select <strong>{fixture.product.name}</strong> in the intended workspace and verify its store ID. This example uses <code>{fixture.product.android_package}</code> in aggregate mode. Repeat setup separately for each app you measure.</p></div>
    </li>
    <li>
      <div class="walkthrough-number" aria-hidden="true">02</div>
      <div><h3>Check a shared test link</h3><p>Create a link with <code>test_mode=true</code> and verify the registered store destination. The shared campaign value stays the same between visits. This establishes redirect behavior, not an installation.</p><p class="small muted">The checked fixture follows the link twice: no individual click or install records are created, and acquisition evidence stays empty.</p></div>
    </li>
    <li>
      <div class="walkthrough-number" aria-hidden="true">03</div>
      <div><h3>Waiting for acquisition data</h3><p>Before the import, the app has no acquisition rows. The report says unknown, not zero. In the panel, <strong>Not reported</strong> means the evidence is unavailable.</p>
        <dl class="walkthrough-status"><div><dt>Acquisition evidence</dt><dd>Not reported</dd></div><div><dt>Campaign revenue</dt><dd>Not reported</dd></div><div><dt>Automatic sources</dt><dd>None connected in this example</dd></div></dl>
        <p class="small muted">Saving a key, observing a worker heartbeat and importing a report are separate checks. This manual-import fixture has no automatic source or provider job.</p>
      </div>
    </li>
    <li>
      <div class="walkthrough-number" aria-hidden="true">04</div>
      <div><h3>Inspect the imported evidence</h3><p>Use <strong>Import aggregate data</strong> to supply authorized, normalized acquisition rows, then check the source and dates. Here, {fixture.rows.length} invented campaign rows produce the {acquisitions} synthetic acquisitions above.</p>
        <dl class="walkthrough-status"><div><dt>Source</dt><dd><code>{fixture.source}</code></dd></div><div><dt>Report window</dt><dd>{fixture.period.label}</dd></div><div><dt>Campaign revenue</dt><dd>Still not reported</dd></div></dl>
        <p>The count comes from this one source, not link traffic. Top-level aggregate totals stay null; read the source-labelled rows. Reimporting the same rows replaces them rather than doubling the result. Automatic sources remain unconnected after this manual import.</p>
      </div>
    </li>
  </ol>

  <details class="walkthrough-evidence">
    <summary>Inspect the API field excerpts</summary>
    <p>These excerpts omit generated IDs and timestamps. The downloadable fixture contains synthetic inputs and expected fields, checked against the authenticated service.</p>
    <h3>Before import</h3><pre><code>{JSON.stringify(fixture.before_import, null, 2)}</code></pre>
    <h3>After import</h3><pre><code>{JSON.stringify(after, null, 2)}</code></pre>
  </details>
  <div class="walkthrough-links"><a href="/examples/first-report.json">Download the synthetic fixture ↗</a><a href="/guides/why-app-install-data-is-missing/">Why is my app missing data? →</a></div>
  <p class="small muted">No customer results, revenue attribution or independently verified provider coverage are implied. For native store connections, check the <a href="/docs/google-play/">Google Play</a> or <a href="/docs/app-store/">App Store</a> setup and release status.</p>
</section>
