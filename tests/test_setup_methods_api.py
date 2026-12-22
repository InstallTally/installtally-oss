"""App and MCP share one durable method/guide contract and owner boundary."""
from test_provider_setup_api import mcp, value

pytest_plugins = ["test_provider_setup_api"]


def test_owner_app_selects_and_mcp_resumes_same_guide(api):
    base = f'/internal/app/products/{api["product"]}/provider-setups'
    client, headers = api["client"], api["headers"]
    setup = client.post(base, headers=headers, json={"provider": "app_store"}).json()
    detail = base + '/' + setup['id']
    response = client.post(detail + '/method', headers=headers, json={"method": "guided", "expected_revision": 1})
    assert response.status_code == 200, response.text
    assert response.json()["setup_method"] == 'guided'
    token = api['token']().access_token
    guide = value(mcp(api, token, 'get_provider_setup_guide', setup_id=setup['id']))
    assert guide['provider'] == 'app_store'
    result = mcp(api, token, 'confirm_provider_setup_step', setup_id=setup['id'], step_id='account', expected_revision=2)
    assert not result.json()['result'].get('isError'), result.text
    assert client.get(detail + '/guide', headers=headers).json()['steps'][0]['status'] == 'owner_confirmed'
    assert client.post(detail + '/method', headers=headers, json={"method": "existing", "expected_revision": 1}).status_code == 400


def test_mcp_method_requires_owner_write_and_rejects_unavailable_assistance(api):
    setup = api['setups'].start(api['owner'],api['ws'],api['product'],'google_play')
    for token in (api['token'](api['editor']).access_token, 'fixture-legacy-key'):
        response = mcp(api, token, 'select_provider_setup_method',setup_id=setup['id'],method='guided',expected_revision=1)
        assert response.json()['result'].get('isError')
    token = api['token']().access_token
    denied = mcp(api, token, 'select_provider_setup_method',setup_id=setup['id'],method='assisted',expected_revision=1)
    assert denied.json()['result'].get('isError')
    selected = mcp(api, token, 'select_provider_setup_method',setup_id=setup['id'],method='existing',expected_revision=1)
    assert not selected.json()['result'].get('isError'), selected.text
    assert value(selected)['setup_method'] == 'existing'


def test_private_upload_ticket_rejects_stale_method_revision(api):
    base=f'/internal/app/products/{api["product"]}/provider-setups'
    client,headers=api['client'],api['headers']
    setup=client.post(base,headers=headers,json={'provider':'google_play'}).json()
    detail=base+'/'+setup['id']
    client.post(detail+'/method',headers=headers,json={'method':'existing','expected_revision':1})
    stale=client.post(detail+'/handoff',headers=headers,json={'acknowledge_provider_access':True,'expected_revision':1})
    assert stale.status_code == 400
    fresh=client.post(detail+'/handoff',headers=headers,json={'acknowledge_provider_access':True,'expected_revision':2})
    assert fresh.status_code == 200, fresh.text
