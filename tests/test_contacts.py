"""Customer email from a verified Google sign-in and the separate news choice."""

import subprocess
import sys

import pytest
from test_account_api import PREFIX, app_client, headers, new_workspace, signed_login  # noqa: F401
from test_oidc import finish, login, start  # noqa: F401

from fpmeasure.accounts import AccountError
from fpmeasure.contacts import Contacts


def sign_in(flow, provider, **claims):
    provider.claim_changes = claims
    begun, state = start(flow, provider)
    return flow.accounts.authenticate(finish(flow, begun, state).token)


def test_login_asks_for_the_email_and_stores_only_a_verified_one(login):  # noqa: F811
    flow, provider = login
    contacts = Contacts(flow.accounts)
    account = sign_in(flow, provider, email="Ada@Example.com", email_verified=True)
    assert provider.authorization["scope"] == ["openid email"]
    assert contacts.view(account)["email"] == "Ada@Example.com"
    for claims in (
        {"email": "evil@example.com", "email_verified": False},
        {"email": "evil@example.com", "email_verified": "true"},
        {"email": "evil@example.com"},
        {"email": "a\nBcc: b@example.com", "email_verified": True},
        {"email": "no-at-sign", "email_verified": True},
        {"email": 7, "email_verified": True},
        {"email": "a" * 250 + "@example.com", "email_verified": True},
        {},
    ):
        assert sign_in(flow, provider, **claims) == account
        assert contacts.view(account)["email"] == "Ada@Example.com"


def test_a_changed_address_replaces_the_old_one_and_keeps_the_news_choice(login):  # noqa: F811
    flow, provider = login
    contacts = Contacts(flow.accounts)
    account = sign_in(flow, provider, email="old@example.com", email_verified=True)
    contacts.choose_news(account, True)
    sign_in(flow, provider, email="new@example.com", email_verified=True)
    assert contacts.recipients("news") == ["new@example.com"]
    with flow.accounts.service.db() as db:
        assert "old@example.com" not in "\n".join(db.iterdump())


def test_an_address_never_links_two_identities(login):  # noqa: F811
    flow, provider = login
    first = sign_in(flow, provider, email="shared@example.com", email_verified=True)
    second = sign_in(flow, provider, sub="customer-456", email="shared@example.com", email_verified=True)
    assert first != second


def test_news_needs_a_recorded_choice_and_can_be_withdrawn(login):  # noqa: F811
    flow, provider = login
    contacts = Contacts(flow.accounts)
    account = sign_in(flow, provider, email="ada@example.com", email_verified=True)
    other = sign_in(flow, provider, sub="customer-456", email="bob@example.com", email_verified=True)
    assert contacts.view(account)["news"] is None
    assert contacts.recipients("service") == ["ada@example.com", "bob@example.com"]
    assert contacts.recipients("news") == []
    contacts.choose_news(account, True)
    contacts.choose_news(other, False)
    assert contacts.view(account)["news"] is True
    assert contacts.view(other)["news"] is False
    assert contacts.recipients("news") == ["ada@example.com"]
    contacts.choose_news(account, False)
    assert contacts.recipients("news") == []
    with flow.accounts.service.db() as db:
        rows = [tuple(r) for r in db.execute("SELECT account_id,granted,wording FROM news_choices ORDER BY id")]
    wording = contacts.view(account)["news_wording"]
    assert rows == [(account, 1, wording), (other, 0, wording), (account, 0, wording)]
    with pytest.raises(AccountError):
        contacts.recipients("everyone")


def test_news_cannot_be_turned_on_without_an_address(login):  # noqa: F811
    flow, provider = login
    contacts = Contacts(flow.accounts)
    account = sign_in(flow, provider)
    assert contacts.view(account)["email"] is None
    with pytest.raises(AccountError, match="Sign out and sign in again"):
        contacts.choose_news(account, True)
    contacts.choose_news(account, False)


def test_only_the_signed_in_person_reads_and_changes_their_contact(app_client):  # noqa: F811
    client, _, provider = app_client
    session = signed_login(client, provider)
    path = PREFIX + "/me/news"
    assert client.get(PREFIX + "/me", headers=headers(session)).json()["contact"]["email"] is None
    provider_claims = {"sub": "customer-123", "email": "ada@example.com", "email_verified": True}
    session = signed_login(client, provider, **provider_claims)
    workspace = new_workspace(client, session)
    body = client.post(path, headers=headers(session), json={"granted": True})
    assert body.status_code == 200, body.text
    contact = client.get(PREFIX + "/me", headers=headers(session)).json()["contact"]
    assert (contact["email"], contact["news"]) == ("ada@example.com", True)
    members = client.get(f"{PREFIX}/workspaces/{workspace['id']}/members", headers=headers(session)).text
    assert "ada@example.com" not in members
    assert client.post(path, headers=headers(), json={"granted": True}).status_code == 401
    without_proof = {k: v for k, v in headers(session).items() if k != "X-Fpmeasure-CSRF"}
    assert client.post(path, headers=without_proof, json={"granted": True}).status_code == 403
    for invalid in ({}, {"granted": "yes"}, {"granted": True, "account_id": "x"}):
        assert client.post(path, headers=headers(session), json=invalid).status_code == 400


def test_operator_command_counts_by_default_and_lists_only_on_request(login):  # noqa: F811
    flow, provider = login
    account = sign_in(flow, provider, email="ada@example.com", email_verified=True)
    Contacts(flow.accounts).choose_news(account, True)
    command = [sys.executable, "-m", "fpmeasure.contacts", "--db", str(flow.accounts.service.db_path), "--audience", "news"]
    counted = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    assert counted.strip() == "news: 1"
    listed = subprocess.run([*command, "--show"], capture_output=True, text=True, check=True).stdout
    assert listed.split() == ["ada@example.com"]
