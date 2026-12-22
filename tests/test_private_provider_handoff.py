"""An OAuth owner delegates one private upload to an ephemeral local recipient."""

import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from test_provider_setup_api import mcp, value

pytest_plugins = ["test_provider_setup_api"]


def decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


@pytest.fixture
def recipient():
    private = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    public = (
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    return private, public


def issue(api, recipient, token=None, provider="app_store"):
    token = token or api["token"]()
    setup = value(
        mcp(
            api,
            token.access_token,
            "begin_provider_setup",
            product_id=api["product"],
            provider=provider,
        )
    )
    response = mcp(
        api,
        token.access_token,
        "prepare_provider_handoff",
        setup_id=setup["id"],
        recipient_id="r" * 43,
        recipient_public_key=recipient[1],
        acknowledge_provider_access=True,
    )
    assert response.status_code == 200 and not response.json()["result"].get(
        "isError"
    ), response.text
    envelope = value(response)
    key = recipient[0].decrypt(
        decode(envelope["key"]),
        padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None
        ),
    )
    payload = json.loads(
        AESGCM(key).decrypt(
            decode(envelope["nonce"]),
            decode(envelope["ciphertext"]),
            b"installtally-private-handoff-v1",
        )
    )
    assert payload["setup_id"] == setup["id"]
    assert payload["recipient_id"] == "r" * 43
    assert payload["token"] not in response.text
    assert token.access_token not in json.dumps(payload)
    assert token.refresh_token not in json.dumps(payload)
    return setup, payload, token


def upload(api, payload, secret="PRIVATE_FIXTURE"):
    return api["client"].put(
        payload["upload_url"],
        headers={"Authorization": "ProviderHandoff " + payload["token"]},
        json={"credentials": {"private_key": secret}},
    )


def test_mcp_recipient_delegation_uploads_without_browser_session_or_plaintext(
    api, recipient
):
    setup, payload, _ = issue(api, recipient)
    assert (
        payload["upload_url"]
        == api["setups"].service.public_url + "/private/provider-handoff"
    )
    result = upload(api, payload)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["credential_saved"] is True
    assert "PRIVATE_FIXTURE" not in result.text and payload["token"] not in result.text
    assert upload(api, payload).status_code == 400
    with api["setups"].service.db() as db:
        dump = "\n".join(db.iterdump())
    assert "PRIVATE_FIXTURE" not in dump and payload["token"] not in dump
    assert (
        api["setups"].credentials(api["owner"], api["ws"], setup["id"])["private_key"]
        == "PRIVATE_FIXTURE"
    )


@pytest.mark.parametrize(
    "change", ["revoke", "expire", "cancel", "destination", "demote", "remove"]
)
def test_authority_is_rechecked_at_private_receipt(api, recipient, change):
    setup, payload, token = issue(api, recipient)
    if change == "revoke":
        access = api["grants"].load_access(token.access_token)
        api["grants"].revoke_grant(api["owner"], access.grant_id)
    elif change == "expire":
        api["setups"].clock = lambda: payload["expires_at"] + 1
    elif change == "cancel":
        api["setups"].cancel(
            api["owner"], api["ws"], setup["id"], expected_revision=setup["revision"]
        )
    elif change == "destination":
        with api["setups"].service.db() as db:
            db.execute(
                "UPDATE products SET config=json_set(config,'$.ios_app_id','9999999999') WHERE id=?",
                (api["product"],),
            )
    else:
        accounts = api["accounts"]
        accounts.set_member(api["owner"], api["ws"], api["editor"], "owner")
        if change == "demote":
            accounts.set_member(api["editor"], api["ws"], api["owner"], "viewer")
        else:
            accounts.remove_member(api["editor"], api["ws"], api["owner"])
            accounts.set_member(api["editor"], api["ws"], api["owner"], "owner")
    assert upload(api, payload).status_code in (400, 403)
    with api["setups"].service.db() as db:
        assert (
            db.execute(
                "SELECT ciphertext FROM provider_setups WHERE id=?", (setup["id"],)
            ).fetchone()[0]
            is None
        )


def test_no_ticket_for_legacy_read_only_editor_or_missing_acknowledgement(
    api, recipient
):
    setup, _, _ = issue(api, recipient)
    for raw, ack in [
        ("fixture-legacy-key", True),
        (api["token"](api["editor"]).access_token, True),
        (api["token"](scopes=("fpmeasure:read",)).access_token, True),
        (api["token"]().access_token, False),
    ]:
        response = mcp(
            api,
            raw,
            "prepare_provider_handoff",
            setup_id=setup["id"],
            recipient_id="r" * 43,
            recipient_public_key=recipient[1],
            acknowledge_provider_access=ack,
        )
        assert response.json()["result"]["isError"]


def test_foreign_workspace_setup_cannot_receive_an_owner_capability(api, recipient):
    foreign = api["accounts"].create_workspace(api["owner"], "Foreign")["id"]
    product = api["setups"].service.create_product(
        foreign, "foreign", "Foreign", ios_app_id="1234567890"
    )["id"]
    setup = api["setups"].start(api["owner"], foreign, product, "app_store")
    response = mcp(
        api,
        api["token"]().access_token,
        "prepare_provider_handoff",
        setup_id=setup["id"],
        recipient_id="r" * 43,
        recipient_public_key=recipient[1],
        acknowledge_provider_access=True,
    )
    assert response.json()["result"]["isError"]
    with api["setups"].service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM provider_setup_handoffs").fetchone()[0]
            == 0
        )


def test_revocation_while_private_key_validation_runs_prevents_commit(api, recipient):
    _, payload, token = issue(api, recipient)
    access = api["grants"].load_access(token.access_token)

    def validate(provider, credentials):
        api["grants"].revoke_grant(api["owner"], access.grant_id)
        return credentials

    api["setups"].validate_credentials = validate
    assert upload(api, payload).status_code == 403
    with api["setups"].service.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM provider_setups WHERE ciphertext IS NOT NULL"
            ).fetchone()[0]
            == 0
        )


def test_real_node_companion_and_http_mcp_interoperate_without_browser_authority(
    api, tmp_path
):
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    assert node, "Node is required to verify the bundled private MCP boundary"
    module = (
        Path("packages/installtally-ai-plugin/scripts/private-companion.mjs")
        .resolve()
        .as_uri()
    )
    credential = tmp_path / "reader.json"
    credential.write_text(json.dumps({"private_key": "PRIVATE_CROSS_LANGUAGE_FIXTURE"}))
    credential.chmod(0o600)
    raw = api["token"]().access_token
    setup = value(
        mcp(
            api,
            raw,
            "begin_provider_setup",
            product_id=api["product"],
            provider="app_store",
        )
    )
    script = r"""
import { createInterface } from 'node:readline';
const input = createInterface({input:process.stdin})[Symbol.asyncIterator]();
const read = async () => JSON.parse((await input.next()).value);
const config = await read();
const {createTransfers} = await import(config.module);
const transfers=createTransfers({apiOrigin:config.origin,clock:()=>config.now,
  fetchImpl:async(url,options)=>{
    process.stdout.write(JSON.stringify({url,headers:options.headers,body:options.body})+'\n');
    const reply=await read(); return new Response(JSON.stringify(reply),{headers:{'content-type':'application/json'}});
  }});
const recipient=await transfers.prepare({setup:config.setup,credential_file:config.path});
process.stdout.write(JSON.stringify(recipient)+'\n');
const envelope=await read();
const result=await transfers.complete({recipient_id:recipient.recipient_id,envelope});
process.stdout.write(JSON.stringify(result)+'\n');
process.exit(0);
"""
    child = subprocess.Popen(
        [node, "--input-type=module", "-e", script],
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    def send(value):
        child.stdin.write(json.dumps(value) + "\n")
        child.stdin.flush()

    try:
        send(
            {
                "module": module,
                "origin": api["setups"].service.public_url,
                "now": int(api["setups"].clock()),
                "path": str(credential),
                "setup": setup,
            }
        )
        recipient = json.loads(child.stdout.readline())
        envelope = value(
            mcp(
                api,
                raw,
                "prepare_provider_handoff",
                setup_id=setup["id"],
                recipient_id=recipient["recipient_id"],
                recipient_public_key=recipient["recipient_public_key"],
                acknowledge_provider_access=True,
            )
        )
        send(envelope)
        request = json.loads(child.stdout.readline())
        response = api["client"].put(
            request["url"], headers=request["headers"], content=request["body"]
        )
        assert response.status_code == 200
        send(response.json())
        result = json.loads(child.stdout.readline())
        assert result["state"] == "credentials_saved"
        assert "PRIVATE_CROSS_LANGUAGE_FIXTURE" not in json.dumps(result)
        assert child.wait(timeout=5) == 0
        assert child.stderr.read() == ""
        assert (
            api["setups"].credentials(api["owner"], api["ws"], setup["id"])[
                "private_key"
            ]
            == "PRIVATE_CROSS_LANGUAGE_FIXTURE"
        )
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=5)


def test_browser_ticket_cannot_be_used_on_the_companion_transport(api):
    setup = api["setups"].start(api["owner"], api["ws"], api["product"], "app_store")
    ticket = api["setups"].handoff(api["owner"], api["ws"], setup["id"])
    response = upload(
        api, {"upload_url": "/private/provider-handoff", "token": ticket["token"]}
    )
    assert response.status_code in (400, 403)


def test_foreign_recipient_invalid_key_and_forged_token_are_safe(api, recipient):
    setup, _, token = issue(api, recipient)
    for key in ["PRIVATE_UNTRUSTED_KEY", recipient[1].replace("PUBLIC", "PRIVATE")]:
        response = mcp(
            api,
            token.access_token,
            "prepare_provider_handoff",
            setup_id=setup["id"],
            recipient_id="r" * 43,
            recipient_public_key=key,
            acknowledge_provider_access=True,
        )
        assert response.json()["result"]["isError"]
        assert key not in response.text
    assert (
        upload(
            api, {"upload_url": "/private/provider-handoff", "token": "x" * 43}
        ).status_code
        == 400
    )


def test_store_setup_runs_in_the_workspace_of_the_app_when_there_are_several(api, recipient):
    from fpmeasure.oauth_grants import READ, WRITE

    accounts, grants = api["accounts"], api["grants"]
    other = accounts.create_workspace(api["owner"], "Other")["id"]
    challenge = base64.urlsafe_b64encode(b"c" * 32).rstrip(b"=").decode()
    code = grants.issue_code(
        api["owner"], [other, api["ws"]], "test",
        "https://client.example.test/callback", challenge, [READ, WRITE],
    )
    token = grants.exchange_code("test", code.code)
    setup, payload, _ = issue(api, recipient, token)
    assert payload["workspace"] == api["ws"]
    read = value(mcp(api, token.access_token, "get_provider_setup", setup_id=setup["id"]))
    assert read["id"] == setup["id"]
    access = grants.load_access(token.access_token)
    grants.remove_workspace(api["owner"], access.grant_id, api["ws"])
    refused = mcp(api, token.access_token, "get_provider_setup", setup_id=setup["id"])
    assert refused.json()["result"].get("isError")
    # The upload ticket came from this connection, so it ends with the workspace.
    assert upload(api, payload).status_code in (400, 403)


def test_only_an_owner_role_in_that_workspace_can_set_up_a_store(api):
    from fpmeasure.oauth_grants import READ, WRITE

    accounts, grants = api["accounts"], api["grants"]
    own = accounts.create_workspace(api["editor"], "Own")["id"]
    challenge = base64.urlsafe_b64encode(b"c" * 32).rstrip(b"=").decode()
    code = grants.issue_code(
        api["editor"], [own, api["ws"]], "test",
        "https://client.example.test/callback", challenge, [READ, WRITE],
    )
    token = grants.exchange_code("test", code.code)
    refused = mcp(
        api, token.access_token, "begin_provider_setup",
        product_id=api["product"], provider="app_store",
    )
    assert refused.json()["result"].get("isError")
    assert "permission" in refused.text.lower()
