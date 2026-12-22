import base64
import json
import uuid

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from starlette.testclient import TestClient

from fpmeasure.server import create_app
from fpmeasure.service import Service


@pytest.fixture
def apps(tmp_path):
    service = Service(tmp_path / "service.sqlite", "http://127.0.0.1:8766")
    paths = ["/v1/products/" + service.create_product(owner, slug, slug, ios_app_id=app)["id"]
             for owner, slug, app in [("team", "one", "525463029"), ("team", "two", "525463030"),
                                      ("other", "three", "525463029")]]
    with TestClient(create_app(service, {"workspace-secret": "team"}), base_url=service.public_url) as client:
        client.headers["Authorization"] = "Bearer workspace-secret"
        client.fixture_service = service
        yield client, paths


# Apple's published SKAdNetwork 4 web example.
WEB = {"version": "4.0", "ad-network-id": "com.example", "source-identifier": "5239",
       "app-id": 525463029, "transaction-id": "6aafb7a5-0170-41b5-bbe4-fe71dedf1e30",
       "redownload": False, "source-domain": "example.com", "fidelity-type": 1, "did-win": True,
       "conversion-value": 63, "postback-sequence-index": 0,
       "attribution-signature": "MEUCIGRmSMrqedNu6uaHyhVcifs118R5z/AB6cvRaKrRRHWRAiEAv96ne3dKQ5kJpbsfk4eYiePmrZUU6sQmo+7zfP/1Bxo="}


def test_verified_skan_and_workspace_boundaries(apps):
    c, (one, two, foreign) = apps
    path = one + "/ios-postbacks"
    assert c.post(path, json=WEB).status_code == 200
    assert c.post(path, json=WEB | {"app-id": 525463030}).status_code == 400
    assert c.post(path, json=WEB | {"source-identifier": "1234"}).status_code == 400
    assert c.post(two + "/ios-postbacks", json=WEB).status_code == 400
    assert c.post(foreign + "/ios-postbacks", json=WEB).status_code in (400, 404)
    assert c.post(path, json=WEB, headers={"Authorization": ""}).status_code == 401


def signed(key, **overrides):
    def enc(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=")
    payload = {"postback-identifier": str(uuid.uuid4()), "advertised-item-identifier": 525463029,
               "conversion-type": "download", "ad-network-identifier": "test.adattributionkit",
               "source-identifier": "0123", "did-win": True, "postback-sequence-index": 0} | overrides
    msg = enc(b'{"kid":"apple-cas-identifier/0","alg":"ES256"}') + b"." + enc(json.dumps(payload).encode())
    r, s = utils.decode_dss_signature(key.sign(msg, ec.ECDSA(hashes.SHA256())))
    return {"jws-string": (msg + b"." + enc(r.to_bytes(32) + s.to_bytes(32))).decode(),
            "conversion-value": 1, "ignored": "private-fixture"}


def test_aak_replay_suppression_and_separate_windows(apps, monkeypatch):
    c, (one, two, _) = apps
    key = ec.generate_private_key(ec.SECP256R1())
    path = one + "/ios-postbacks"
    row = signed(key)
    assert c.post(path, json=row).status_code == 400
    monkeypatch.setattr("fpmeasure.ios_postbacks.APPLE_KEY", key.public_key())
    for item in [row] * 6 + [signed(key) for _ in range(3)]:
        assert c.post(path, json=item).status_code == 200
    def report(suffix=""):
        return c.get(one + "/report" + suffix).json()["ios_postbacks"]
    assert report() == []
    for field in [{"conversion-type": "redownload"}, {"postback-sequence-index": 1}, {"did-win": False}]:
        assert c.post(path, json=signed(key, **field)).status_code == 200
    assert report() == []
    assert c.post(path, json=signed(key)).status_code == 200
    [group] = report()
    assert group == {"received_day": group["received_day"], "framework": "AdAttributionKit",
                     "network": "test.adattributionkit", "source_identifier": "0123",
                     "conversion_type": "download", "window_index": 0, "postbacks": 5,
                     "unsigned_values": [{"value": "fine:1", "postbacks": 5}]}
    assert report("?test_mode=true") == report("?until=2000-01-01") == []
    assert c.get(two + "/report").json()["ios_postbacks"] == []
    assert c.get(one + "/report").json()["totals"]["installs"] is None


def test_malformed_and_oversized_data_do_not_reach_storage(apps):
    c, (one, _, _) = apps
    path = one + "/ios-postbacks"
    for obj in [{"jws-string": []}, {"jws-string": "broken"}, WEB | {"extra": "a" * 17000}]:
        assert c.post(path, json=obj).status_code == 400
    assert c.post(path, content="[" * 1100 + "]" * 1100).status_code == 400
    assert c.get(one + "/report").json()["ios_postbacks"] == []


def test_replays_cannot_replace_unsigned_values_or_join_products(apps, monkeypatch):
    c, (one, two, _) = apps
    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr("fpmeasure.ios_postbacks.APPLE_KEY", key.public_key())
    for i in range(5):
        row = signed(key, **{"advertised-item-identifier": 525463030})
        assert c.post(one + "/ios-postbacks", json=row).status_code == 400
        assert c.post(two + "/ios-postbacks", json=row | {"conversion-value": i}).status_code == 200
        assert c.post(two + "/ios-postbacks", json=row | {"conversion-value": 62}).status_code == 200
    [group] = c.get(two + "/report").json()["ios_postbacks"]
    assert group["postbacks"] == 5 and group["unsigned_values"] == []


def test_hosted_copy_uses_only_operator_binding_and_signed_app_id(apps, monkeypatch):
    old, (one, two, foreign) = apps
    path = "/.well-known/appattribution/report-attribution/"
    key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr("fpmeasure.ios_postbacks.APPLE_KEY", key.public_key())
    assert old.post(path, json=signed(key)).status_code == 404
    service = old.fixture_service
    bindings = {"525463029": ["team", one.split("/")[-1]]}
    with TestClient(create_app(service, {"workspace-secret": "team"}, ios_bindings=bindings),
                    base_url=service.public_url) as public:
        assert public.post(path, json=WEB).status_code == 400
        assert public.post(path, json={"jws-string": "invalid"}).status_code == 400
        assert public.post(path, json=signed(key, **{"advertised-item-identifier": 525463030})).status_code == 404
        for _ in range(5):
            assert public.post(path, json=signed(key) | {"product_id": foreign}).status_code == 200
        assert public.get(one + "/report").status_code == 401
    assert old.get(one + "/report").json()["ios_postbacks"][0]["postbacks"] == 5
    assert old.get(two + "/report").json()["ios_postbacks"] == []


def test_hosted_skan_accepts_only_signed_skan_and_deduplicates(apps):
    old, (one, two, _) = apps
    service = old.fixture_service
    bindings = {"525463029": ["team", one.split("/")[-1]]}
    path = "/.well-known/skadnetwork/report-attribution/"
    with TestClient(create_app(service, {"workspace-secret": "team"}, ios_bindings=bindings),
                    base_url=service.public_url) as public:
        assert public.post(path, json=WEB).status_code == 200
        assert public.post(path, json=WEB | {"conversion-value": 2}).status_code == 200
        assert public.post(path, json=WEB | {"jws-string": "mixed"}).status_code == 400
        assert public.post(path, json=WEB | {"app-id": 525463030}).status_code == 400
        assert public.post(path, json=WEB | {"version": "3.0"}).status_code == 400
    with service.db() as db:
        assert [tuple(r) for r in db.execute("SELECT product_id,framework,n FROM ios_counts")] == [
            (one.split("/")[-1], "SKAdNetwork", 1)]
