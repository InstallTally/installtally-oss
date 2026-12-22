"""Managed readers remain bound to an operator-approved customer identity."""
import pytest
from fpmeasure.play_connections import PlayConnections
from fpmeasure.managed_play_readers import ManagedPlayReaders
from fpmeasure.service import ServiceError
from fpmeasure.accounts import PermissionDenied
from test_play_connections import setup, private_key, keys, BUCKET, connect


def configured(s):
    registry = ManagedPlayReaders(s.info, 'fixture-project', [dict(
        workspace=s.ws, product_id=s.product, source_id='managed', bucket=BUCKET,
        target_email='managed@fixture-project.iam.gserviceaccount.com',
    )], downloader_factory=lambda info, **kw: s.factory(info))
    return PlayConnections(s.accounts, keys(), clock=lambda:s.clock[0],
        downloader_factory=s.factory, managed_readers=registry)


def test_managed_connection_reuses_worker_and_disconnect_fences_download(setup):
    s=setup
    vault=configured(s)
    result=vault.connect_managed(s.owner,s.ws,s.product,'managed',BUCKET,months_back=1)
    assert result['credential_state']=='configured'
    assert 'private_key' not in str(result)
    source=vault.worker_plan().sources[0]
    selection=dict(bucket=BUCKET,package_name=source.package_name,month=source.months[0],breakdown='country')
    assert source.downloader.fetch(**selection).data
    vault.disconnect(s.owner,s.ws,s.product,'managed',expected_revision=1)
    with pytest.raises(ServiceError, match='source_changed'):
        source.downloader.fetch(**selection)
    assert not vault.worker_plan().sources


@pytest.mark.parametrize('change',[{'bucket':'pubsite_prod_rev_99'},{'source_id':'other'}])
def test_managed_binding_cannot_be_selected_for_another_source(setup,change):
    s=setup
    args=dict(account_id=s.owner,workspace=s.ws,product_id=s.product,source_id='managed',bucket=BUCKET)
    with pytest.raises(ServiceError):
        configured(s).connect_managed(**(args|change))
    assert not s.vault.worker_plan().sources


def test_only_owner_can_bind_and_customer_json_cannot_select_managed_reader(setup):
    s=setup
    with pytest.raises(PermissionDenied):
        configured(s).connect_managed(s.editor,s.ws,s.product,'managed',BUCKET)
    with pytest.raises(ServiceError):
        connect(s,credentials={'type':'installtally_managed','reader':'managed'})


def test_legacy_and_managed_sources_coexist_and_runtime_without_registry_fails_closed(setup):
    s=setup
    connect(s)
    vault=configured(s)
    vault.connect_managed(s.owner,s.ws,s.product,'managed',BUCKET)
    assert len(vault.worker_plan().sources)==2
    source=next(x for x in s.vault.worker_plan().sources if x.source_id=='managed')
    with pytest.raises(ServiceError):
        source.downloader.fetch(bucket=BUCKET,package_name=source.package_name,month=source.months[0],breakdown='country')
