<script>
  import fixture from '../../static/examples/first-report.json';
  let { expanded = false } = $props();
  const campaigns = fixture.rows;
  const acquisitions = campaigns.reduce((total, campaign) => total + campaign.installs, 0);
  const largestCampaign = Math.max(...campaigns.map(campaign => campaign.installs));
</script>

<div class="sample-report">
  <div class="report-toolbar"><span class="report-brand"><span class="app-icon" aria-hidden="true">o</span> {fixture.product.name} <span class="muted">/ Acquisition</span></span><span class="sample-label">Sample data</span></div>
  <div class="report-content">
    <div class="report-heading"><div><p class="eyebrow">Google Play · Synthetic report</p><h2>Your launch, in focus.</h2></div><span class="report-period">{fixture.period.label}</span></div>
    <div class="report-metrics"><div><span class="small muted">Store-reported acquisitions</span><strong>{acquisitions}<span class="metric-dot" aria-hidden="true"></span></strong></div><div><span class="small muted">Campaigns in this report</span><strong>{campaigns.length}</strong></div><div class="metric-context"><span class="small muted">Measurement</span><strong class="text-metric">Aggregate</strong><span class="small muted">No individual click records</span></div></div>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users must be able to scroll the data table when zoomed.) -->
    <div class="table-scroll" role="region" aria-label="Sample campaign acquisitions" tabindex="0">
      <table class="report-table"><caption class="sr-only">Synthetic acquisitions for one source and one reporting period. Not customer results.</caption><thead><tr><th scope="col">Campaign</th><th scope="col">Channel</th><th scope="col" class="numeric">Acquisitions</th><th scope="col" class="bar-column"><span class="sr-only">Relative volume</span></th></tr></thead><tbody>{#each campaigns as campaign}<tr><th scope="row">{campaign.campaign}</th><td>{campaign.channel}</td><td class="numeric">{campaign.installs}</td><td class="bar-column"><span class="data-bar" style:width={campaign.installs / largestCampaign * 100 + '%'}></span></td></tr>{/each}</tbody></table>
    </div>
    <div class="report-note"><span class="status-dot" aria-hidden="true"></span><span>One source. Shared campaign tags. No device identifiers.</span>{#if !expanded}<a href="/demo/">Explore the sample <span aria-hidden="true">↗</span></a>{/if}</div>
    {#if expanded}<p class="sample-explanation">All names and numbers here are invented to explain the report. Real acquisition counts must come from a verified provider report. No trend, revenue attribution or customer result is implied.</p>{/if}
  </div>
</div>

