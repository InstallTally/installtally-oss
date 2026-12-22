import { api, BackendError } from '#lib/server/api.js';
import { appleQuery } from '#lib/server/apple-report-query.js';
import { requireWorkspace, pageFailure } from '#lib/server/session.js';

/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  const productId = event.params.product ?? '', sourceId = event.params.source ?? '';
  try {
    const query = appleQuery(event.url.searchParams, ['period', 'limit', 'offset', 'revision', 'periods_before', 'jobs_before_date', 'jobs_before_id']);
    const [product, source, index, jobs] = await Promise.all([
      api.product(event, workspace.id, productId), api.appleSource(event, workspace.id, productId, sourceId),
      api.applePeriods(event, workspace.id, productId, sourceId, query.periods_before ? { before: query.periods_before } : {}),
      api.appleJobs(event, workspace.id, productId, sourceId, { ...(query.jobs_before_date ? { before_processing_date: query.jobs_before_date } : {}), ...(query.jobs_before_id ? { before_instance_id: query.jobs_before_id } : {}) })
    ]);
    const period = query.period ?? index.periods[0]?.period_start ?? '';
    const page = { limit: query.limit ?? '100', ...(query.offset ? { offset: query.offset } : {}), ...(query.revision ? { revision: query.revision } : {}) };
    let report = null;
    if (period) {
      try { report = await api.applePeriod(event, workspace.id, productId, sourceId, period, page); }
      catch (failure) { if (!(failure instanceof BackendError) || failure.status !== 404) throw failure; }
    } else if (query.offset || query.revision || query.limit) {
      throw new BackendError(400, 'Choose a report period before paging its rows.');
    }
    /** @type {Record<string,string>} */ const selection = period ? { period } : {};
    const rowQuery = { ...selection, limit: page.limit };
    return { workspace, product, source, index, jobs, report, period, page,
      canManage: workspace.role === 'owner' && Boolean(event.locals.me?.capabilities?.app_store_connections),
      firstRows: '?' + new URLSearchParams(rowQuery),
      nextRows: report?.next_offset != null ? '?' + new URLSearchParams({ ...rowQuery, offset: String(report.next_offset), revision: String(report.snapshot.revision) }) : null,
      nextPeriods: index.next_before ? '?' + new URLSearchParams({ ...selection, periods_before: index.next_before }) + '#available' : null,
      nextJobs: jobs.next_before ? '?' + new URLSearchParams({ ...selection, jobs_before_date: jobs.next_before.processing_date, jobs_before_id: jobs.next_before.instance_id }) + '#jobs' : null,
      reloadStatus: '?' + new URLSearchParams(selection) + '#jobs'
    };
  } catch (failure) { pageFailure(event, failure); }
}
