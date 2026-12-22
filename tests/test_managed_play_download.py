"""Managed readers use bounded IAM impersonation, never customer JSON keys."""
import base64
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from fpmeasure.connectors.google_play_download import GooglePlayDownloader, DownloadError
from test_google_play_download import Provider, response, DATA, BUCKET, PACKAGE, TOKEN_URI

pytest_plugins = ['test_google_play_download']
PROJECT = 'fixture-project'
TARGET = 'reader@fixture-project.iam.gserviceaccount.com'
IAM = f'https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{TARGET}:generateAccessToken'


def test_managed_reader_uses_exact_target_readonly_scope_and_existing_report_checks(info, key):
    storage = Provider(key)
    calls=[]
    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == TOKEN_URI:
            assertion=parse_qs(request.content.decode())['assertion'][0]
            payload=assertion.split('.')[1]
            claims=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))
            assert claims['scope'] == 'https://www.googleapis.com/auth/iam'
            assert 'sub' not in claims
            return response(200,json_body={'access_token':'operator-token','expires_in':3600,'token_type':'Bearer'})
        if str(request.url) == IAM:
            assert request.headers['authorization'] == 'Bearer operator-token'
            assert json.loads(request.content) == {'delegates':None,'scope':['https://www.googleapis.com/auth/devstorage.read_only'],'lifetime':'3600s'}
            return response(200,json_body={'accessToken':'fixture-token-private','expireTime':(datetime.now(timezone.utc)+timedelta(minutes=59)).strftime('%Y-%m-%dT%H:%M:%SZ')})
        return storage.handle(request)
    downloader=GooglePlayDownloader.for_managed_reader(info, operator_project=PROJECT,target_email=TARGET,transport=httpx.MockTransport(handler))
    result=downloader.fetch(bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country')
    assert result.data == DATA
    assert calls[:2] == [TOKEN_URI,IAM]
    assert len(calls) == 4
    assert downloader.fetch(bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country').data == DATA
    assert len(calls) == 6  # Reuse the unexpired short-lived reader token.


def test_managed_reader_rejects_other_projects_and_principal_injection_before_io(info):
    for target in ['reader@other-project.iam.gserviceaccount.com', TARGET+'/../../other', 'user@example.com']:
        with pytest.raises(DownloadError,match='configuration'):
            GooglePlayDownloader.for_managed_reader(info,operator_project=PROJECT,target_email=target)


@pytest.mark.parametrize('status',[403,302,500])
def test_iam_failures_do_not_expose_body_or_follow_redirect(info,status):
    seen=[]
    def handler(request):
        seen.append(str(request.url))
        if str(request.url)==TOKEN_URI:
            return response(200,json_body={'access_token':'operator-token','expires_in':3600,'token_type':'Bearer'})
        return response(status,content=b'PRIVATE_ERROR_CANARY',headers={'location':'https://evil.example/'})
    downloader=GooglePlayDownloader.for_managed_reader(info,operator_project=PROJECT,target_email=TARGET,transport=httpx.MockTransport(handler))
    with pytest.raises(DownloadError) as failure:
        downloader.fetch(bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country')
    assert 'CANARY' not in str(failure.value)
    assert seen == [TOKEN_URI,IAM]


@pytest.mark.parametrize('payload',[
    {'accessToken':'secret\nheader','expireTime':'2099-01-01T00:00:00Z'},
    {'accessToken':'PRIVATE_CANARY','expireTime':'2099-01-01T00:00:00Z'},
    {'accessToken':'PRIVATE_CANARY','expireTime':'2000-01-01T00:00:00Z'},
    {'accessToken':'PRIVATE_CANARY','expireTime':None},
])
def test_iam_rejects_invalid_token_and_expiry_before_storage(info,payload):
    seen=[]
    def handler(request):
        seen.append(str(request.url))
        if str(request.url)==TOKEN_URI:
            return response(200,json_body={'access_token':'operator-token','expires_in':3600,'token_type':'Bearer'})
        return response(200,json_body=payload)
    downloader=GooglePlayDownloader.for_managed_reader(info,operator_project=PROJECT,target_email=TARGET,transport=httpx.MockTransport(handler))
    with pytest.raises(DownloadError,match='invalid_response') as failure:
        downloader.fetch(bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country')
    assert 'CANARY' not in str(failure.value)
    assert seen == [TOKEN_URI,IAM]


def test_customer_json_validator_cannot_activate_a_managed_identity_reference():
    from fpmeasure.play_connections import _credential
    from fpmeasure.service import ServiceError
    with pytest.raises(ServiceError):
        _credential({'type':'managed','target_email':TARGET,'operator_project':PROJECT})
