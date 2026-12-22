"""Actual Play exports can be stored with gzip content encoding."""
import base64
import gzip
import httpx
import google_crc32c
import pytest
from fpmeasure.connectors.google_play_download import GooglePlayDownloader, DownloadError
from test_google_play_download import key, info, Provider, DATA, BUCKET, PACKAGE


def test_actual_country_header_spelling():
    from fpmeasure.connectors.google_play import parse_store_performance
    data=DATA.decode('utf-16').replace(',Country,', ',Country / region,').encode('utf-16')
    report=parse_store_performance(data,package_name=PACKAGE,month='2026-10',breakdown='country')
    assert report.rows[0].country=='UK'


def compressed_provider(key, raw):
    p=Provider(key)
    p.data=gzip.compress(raw)
    p.metadata_changes={'contentEncoding':'gzip','size':str(len(p.data)),
        'crc32c':base64.b64encode(google_crc32c.value(p.data).to_bytes(4,'big')).decode()}
    p.media_headers={'content-encoding':'gzip'}
    def handle(request):
        if request.url.params.get('alt')=='media':
            assert request.headers['accept-encoding']=='gzip'
            request.headers['accept-encoding']='identity'  # Existing fixture asserts its default.
        return p.handle(request)
    return p,handle


def test_gzip_export_checks_stored_bytes_then_returns_decoded_csv(info,key):
    p,handle=compressed_provider(key,DATA)
    result=GooglePlayDownloader(info,transport=httpx.MockTransport(handle)).fetch(
        bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country')
    assert result.data==DATA
    assert result.generation=='987'


def test_gzip_expansion_is_bounded(info,key,monkeypatch):
    import fpmeasure.connectors.google_play_download as module
    monkeypatch.setattr(module,'MAX_BYTES',1024)
    p,handle=compressed_provider(key,b'A'*2048)
    with pytest.raises(DownloadError,match='invalid_response'):
        GooglePlayDownloader(info,transport=httpx.MockTransport(handle)).fetch(
            bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country')


def test_corrupt_gzip_rejected_after_transport_integrity_check(info,key):
    p,handle=compressed_provider(key,DATA)
    p.data=p.data[:-5]
    p.metadata_changes.update(size=str(len(p.data)),
        crc32c=base64.b64encode(google_crc32c.value(p.data).to_bytes(4,'big')).decode())
    with pytest.raises(DownloadError,match='invalid_response'):
        GooglePlayDownloader(info,transport=httpx.MockTransport(handle)).fetch(
            bucket=BUCKET,package_name=PACKAGE,month='2026-10',breakdown='country')
