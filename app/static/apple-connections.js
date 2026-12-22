// Progressive enhancement for the server-rendered Svelte form. Key material
// stays in its native inputs and the submitted request; it is never persisted.
(() => {
  const form = document.querySelector('[data-apple-form]');
  if (!form) return;
  const message = document.querySelector('[data-discovery-message]');
  const requestStep = form.querySelector('[data-request-step]');
  const reportStep = form.querySelector('[data-report-step]');
  if (!requestStep || !reportStep) return; // Key replacement uses native POST.
  const request = form.elements.namedItem('request_id');
  const report = form.elements.namedItem('report_selection');
  const granularity = form.elements.namedItem('granularity');
  const save = form.querySelector('[data-save]');
  let busy = false;
  function say(text, error = false) {
    message.textContent = text; message.hidden = false;
    message.classList.toggle('error', error);
    message.setAttribute('role', error ? 'alert' : 'status');
  }
  function clearReports() {
    report.replaceChildren(); reportStep.hidden = reportStep.disabled = true; save.disabled = true;
  }
  function clearRequests() {
    request.replaceChildren(); requestStep.hidden = requestStep.disabled = true; clearReports();
  }
  function constrainGranularity() {
    const standard = report.value.endsWith('|standard');
    for (const option of granularity.options) option.disabled = standard && option.value !== 'DAILY';
    if (standard) granularity.value = 'DAILY';
  }
  request.addEventListener('change', clearReports);
  report.addEventListener('change', constrainGranularity);
  form.addEventListener('input', event => {
    if (['issuer_id', 'key_id', 'private_key'].includes(event.target.name)) {
      clearRequests(); message.hidden = true;
    }
  });
  constrainGranularity();
  form.addEventListener('submit', async event => {
    const stage = event.submitter?.dataset.discover;
    if (!stage) return;
    event.preventDefault();
    if (busy) return;
    const body = new FormData(form);
    busy = true; form.inert = true; form.setAttribute('aria-busy', 'true');
    say('Reading Apple reports… This can take up to a minute.');
    let result;
    try {
      const response = await fetch(form.dataset.discoveryUrl + '?stage=' + stage, {
        method: 'POST', body, redirect: 'error', headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(70000)
      });
      result = await response.json();
      if (response.status === 401) { window.location.assign('/login?error=expired'); return; }
      if (!response.ok) throw new Error(typeof result.message === 'string' ? result.message : 'Apple discovery could not complete. Try again.');
    } catch (failure) {
      say(failure instanceof Error && failure.name === 'Error' ? failure.message : 'Apple discovery could not complete. Try again.', true);
      return;
    } finally {
      busy = false; form.inert = false; form.removeAttribute('aria-busy');
    }
    if (stage === 'requests') {
      clearRequests();
      for (const row of result.requests) {
        const option = new Option(`${row.request_id} · ${row.stopped ? 'Stopped' : row.access_type}`, row.request_id);
        option.disabled = row.stopped; request.add(option);
      }
      requestStep.hidden = requestStep.disabled = result.requests.length === 0;
      // Select the first usable request, never a stopped first row.
      request.selectedIndex = [...request.options].findIndex(option => !option.disabled);
      say(result.requests.length ? 'Choose an active request, then find its download reports.' : 'No analytics requests were returned. Ask your App Store Connect administrator to enable report generation.');
      if (result.requests.length) request.focus();
    } else {
      clearReports();
      for (const row of result.reports) report.add(new Option(`${row.variant === 'detailed' ? 'Detailed · campaign dimensions' : 'Standard · aggregate totals'} (${row.report_id})`, `${row.report_id}|${row.variant}`));
      reportStep.hidden = reportStep.disabled = save.disabled = result.reports.length === 0;
      constrainGranularity();
      say(result.reports.length ? 'Choose the report and granularity, then save the connection.' : 'No supported download reports were returned. Apple may still be preparing them; try again after reporting is available.');
      if (result.reports.length) report.focus();
    }
  });
})();
