<script>
  /**
   * Daily bars from a store report, server-rendered with no chart library.
   * Series stack bottom-up with a 2px gap; a day with no reported number gets
   * a dashed stub, never a zero bar. The plot is a labelled image; the same
   * numbers are in the page's "Day by day" table.
   * @type {{ days: Array<Record<string, any>>, series: Array<{key: string, label: string, color: string}>, label: string, unit: string }}
   */
  let { days, series, label, unit } = $props();
  const format = (/** @type {number} */ value) => new Intl.NumberFormat('en').format(value);
  const total = (/** @type {Record<string, any>} */ day) => series.reduce((sum, s) => sum + (day[s.key] ?? 0), 0);
  const known = (/** @type {Record<string, any>} */ day) => series.some((s) => day[s.key] != null);
  /** Round the axis top up to 1, 2 or 5 times a power of ten. */
  const ceiling = $derived.by(() => {
    const peak = Math.max(0, ...days.map(total));
    if (peak === 0) return 1;
    const power = 10 ** Math.floor(Math.log10(peak));
    return [1, 2, 5, 10].map((step) => step * power).find((value) => value >= peak) ?? peak;
  });
  const height = (/** @type {number} */ value) => `${(value / ceiling) * 100}%`;
  const tip = (/** @type {Record<string, any>} */ day) => {
    if (!known(day)) return `${day.day} · not reported`;
    const parts = series.map((s) => `${format(day[s.key] ?? 0)} ${s.label.toLowerCase()}`);
    return `${day.day} · ${day.lower_bound ? 'at least ' : ''}${parts.join(', ')}${day.incomplete ? ' (some countries not reported)' : ''}`;
  };
</script>

<figure class="day-bars">
  <div class="day-bars-plot" role="img" aria-label={label}>
    <div class="day-bars-grid" aria-hidden="true">
      <span style="bottom: 100%"><b>{format(ceiling)}</b></span>
      <span style="bottom: 50%"><b>{format(ceiling / 2)}</b></span>
      <span style="bottom: 0"><b>0</b></span>
    </div>
    <div class="day-bars-cols" aria-hidden="true">
      {#each days as day (day.day)}
        <div class="day-col" data-tip={tip(day)}>
          {#if known(day)}
            {#each series as s (s.key)}{#if day[s.key]}<i style="height: {height(day[s.key])}; background: {s.color}"></i>{/if}{/each}
          {:else}<i class="day-missing"></i>{/if}
        </div>
      {/each}
    </div>
  </div>
  <figcaption class="day-bars-axis">
    <span>{days[0]?.day}</span>
    {#if series.length > 1}
      <span class="day-bars-legend">{#each series as s (s.key)}<span><i style="background: {s.color}"></i>{s.label}</span>{/each}</span>
    {:else}<span class="muted">{unit} per day</span>{/if}
    <span>{days.length > 1 ? days.at(-1)?.day : ''}</span>
  </figcaption>
</figure>
