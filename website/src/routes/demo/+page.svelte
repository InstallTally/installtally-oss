<script>
  import Seo from '#lib/Seo.svelte';
  import SampleReport from '#lib/SampleReport.svelte';
  import DemoWalkthrough from '#lib/DemoWalkthrough.svelte';
</script>
<Seo title="Explore a sample acquisition report" description="Explore a clearly labelled synthetic InstallTally report. See how source-specific campaign acquisitions are presented without individual click records." path="/demo/" noindex={true} />
<section class="wrap demo-section">
  <p class="eyebrow">Sample data · No account needed</p>
  <h1>What a clearer report looks like.</h1>
  <p class="demo-intro">A fictional app. One provider. One reporting period. See the shape of the evidence before connecting your own data.</p>
  <SampleReport expanded={true} />
  <div class="demo-notes">
    <article><h2>What this tells you</h2><p>This synthetic source reports 840 acquisitions across four non-overlapping campaigns. Its campaign totals describe this source and this period only.</p></article>
    <article><h2>What it doesn’t tell you</h2><p>Who installed the app, whether a click caused an install, or exact campaign revenue. InstallTally doesn’t fill those gaps with guesses.</p></article>
  </div>
  <DemoWalkthrough />
  <a class="button" href="/docs/quickstart/">Set up your measurement ↗</a>
  <a href="/docs/measurement/" class="text-link">Understand the metrics →</a>
</section>

