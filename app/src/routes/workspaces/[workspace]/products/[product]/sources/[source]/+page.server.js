import { redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  const productId = event.params.product ?? '', sourceId = event.params.source ?? '';
  try {
    const [product, source, index, jobs] = await Promise.all([
      api.product(event, workspace.id, productId), api.storeSource(event, workspace.id, productId, sourceId),
      api.storeReports(event, workspace.id, productId, sourceId, event.url.searchParams.get('reports_offset') ?? '0'),
      api.storeJobs(event, workspace.id, productId, sourceId, event.url.searchParams.get('jobs_offset') ?? '0')
    ]);
    const month = event.url.searchParams.get('month') ?? index.reports[0]?.month ?? '';
    const breakdown = event.url.searchParams.get('breakdown') ?? index.reports[0]?.breakdown ?? 'country';
    /** @type {Record<string,string>} */ const page = { limit: event.url.searchParams.get('limit') ?? '100' };
    for (const key of ['offset', 'revision']) {
      const value = event.url.searchParams.get(key);
      if (value !== null) page[key] = value;
    }
    let report = null;
    if (month) {
      try { report = await api.storeReport(event, workspace.id, productId, sourceId, month, breakdown, page); }
      catch (failure) { if (!(failure instanceof BackendError) || failure.status !== 404) throw failure; }
    }
    const selection = { month, breakdown };
    const rowQuery = { ...selection, limit: page.limit };
    const nextRows = report?.next_offset != null ? '?' + new URLSearchParams({ ...rowQuery, offset: String(report.next_offset), revision: String(report.snapshot.revision) }) : null;
    const notice = ({ queued: 'Request recorded. Queued work requires a configured worker; this does not prove new data or a running schedule.', unchanged: 'No new work queued. Check job states; failed jobs may need access repaired and an explicit retry.', source: 'Source setting saved. Existing reports are retained.' })[/** @type {'queued'|'unchanged'|'source'} */ (event.url.searchParams.get('notice'))] ?? null;
    let connection = null;
    if (workspace.role === 'owner' && event.locals.me?.capabilities?.google_play_connections) {
      try { connection = await api.playConnection(event, workspace.id, productId, sourceId); }
      catch (failure) { if (!(failure instanceof BackendError) || failure.status !== 404) throw failure; }
    }
    return { workspace, product, source, index, jobs, report, selection, page, nextRows, notice, connection,
      firstRows: '?' + new URLSearchParams(rowQuery),
      defaultMonth: month || new Date().toISOString().slice(0, 7) };
  } catch (failure) { pageFailure(event, failure); }
}

export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  sync: async (event) => {
    const form = await formData(event);
    const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    const month = textField(form, 'month'), breakdown = textField(form, 'breakdown');
    let result;
    try {
      result = await api.requestStoreSync(event, workspace.id, event.params.product ?? '', event.params.source ?? '', {
        months: [month], breakdowns: [breakdown], force: form.get('force') === 'on'
      });
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?' + new URLSearchParams({ month, breakdown, notice: result.status }));
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  setEnabled: async (event) => {
    const form = await formData(event);
    const workspace = await requireWorkspace(event, event.params.workspace ?? '');
    try {
      const enabled = textField(form, 'enabled');
      if (!['true', 'false'].includes(enabled)) throw new BackendError(400, 'Choose whether the source is enabled.');
      await api.setStoreSourceEnabled(event, workspace.id, event.params.product ?? '', event.params.source ?? '', enabled === 'true');
    } catch (failure) { return actionFailure(event, failure); }
    redirect(303, event.url.pathname + '?notice=source');
  }
};
