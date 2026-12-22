import { error, redirect } from '@sveltejs/kit';
import { api, BackendError } from '#lib/server/api.js';
import { requireWorkspace, formData, textField, actionFailure, pageFailure } from '#lib/server/session.js';
import { setupForm, readerInput, reportBucket } from '#lib/server/store-setup.js';

/** @param {import('@sveltejs/kit').RequestEvent} event */
async function owner(event) {
  const workspace = await requireWorkspace(event, event.params.workspace ?? '');
  if (workspace.role !== 'owner') error(403, 'Only a workspace owner can configure store access.');
  return workspace;
}
/** @type {import('@sveltejs/kit').ServerLoad} */
export async function load(event) {
  try {
    const workspace = await owner(event), product = await api.product(event, workspace.id, event.params.product ?? '');
    const { setups } = await api.providerSetups(event, workspace.id, product.id);
    const providers = [{ id:'app_store', label:'App Store', destination:product.config.ios_app_id }, { id:'google_play', label:'Google Play', destination:product.config.android_package }].filter(p=>p.destination);
    const rows = await Promise.all(providers.map(async provider => {
      const setup = setups.find(/** @param {any} s */ s=>s.provider === provider.id);
      return { ...provider, setup:setup ?? null, guide:setup?.setup_method === 'guided' ? await api.providerGuide(event,workspace.id,product.id,setup.id) : null };
    }));
    return { workspace, product, rows };
  } catch (failure) { pageFailure(event, failure); }
}
export const actions = {
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  background: async event => {
    try {
      const workspace=await owner(event), form=await formData(event), product=event.params.product ?? '';
      const {setup_id,expected_revision}=setupForm(form,'method');
      const setup=await api.providerSetup(event,workspace.id,product,setup_id);
      const bucket=setup.provider === 'google_play' ? reportBucket(textField(form,'bucket')) : null;
      await api.providerBackground(event,workspace.id,product,setup_id,{expected_revision,enabled:true,acknowledge_background_setup:form.get('acknowledge_background') === 'on',bucket});
    } catch (failure) { return actionFailure(event,failure); }
    redirect(303,event.url.pathname);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  upload: async event => {
    try {
      const workspace=await owner(event), form=await formData(event), product=event.params.product ?? '';
      const {setup_id,expected_revision}=setupForm(form,'method');
      const setup=await api.providerSetup(event,workspace.id,product,setup_id);
      if (setup.revision !== expected_revision || !['existing','guided'].includes(setup.setup_method)) throw new BackendError(400,'Setup changed. Reload before selecting a reader.');
      if (setup.credential_saved) throw new BackendError(400,'A reader is already saved. Reuse it or manage the existing connection.');
      const credentials=await readerInput(form,setup.provider);
      const handoff=await api.providerHandoff(event,workspace.id,product,setup_id,expected_revision);
      await api.uploadProviderReader(event,workspace.id,product,setup_id,{handoff_token:handoff.token,credentials});
    } catch (failure) { return actionFailure(event,failure); }
    redirect(303,event.url.pathname);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  start: async event => {
    try {
      const workspace = await owner(event), form = await formData(event), provider = textField(form,'provider');
      if (!['app_store','google_play'].includes(provider) || form.getAll('provider').length !== 1) throw new BackendError(400,'Choose a store.');
      await api.startProviderSetup(event,workspace.id,event.params.product ?? '',provider);
    } catch (failure) { return actionFailure(event,failure); }
    redirect(303,event.url.pathname);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  method: async event => {
    try {
      const workspace = await owner(event), { setup_id, ...body } = setupForm(await formData(event),'method');
      await api.selectProviderMethod(event,workspace.id,event.params.product ?? '',setup_id,body);
    } catch (failure) { return actionFailure(event,failure); }
    redirect(303,event.url.pathname);
  },
  /** @param {import('@sveltejs/kit').RequestEvent} event */
  step: async event => {
    try {
      const workspace = await owner(event), { setup_id, ...body } = setupForm(await formData(event),'step');
      await api.confirmProviderStep(event,workspace.id,event.params.product ?? '',setup_id,body);
    } catch (failure) { return actionFailure(event,failure); }
    redirect(303,event.url.pathname);
  }
};
