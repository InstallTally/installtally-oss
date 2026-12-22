"""Delegate a one-use upload to a local MCP recipient, never to model context."""

import base64
import hashlib
import json
import re
import secrets
from asyncio import to_thread

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import Field
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.provider_setup_api import Input, _body
from fpmeasure.service import ServiceError

AAD = b"installtally-private-handoff-v1"
PATH = "/private/provider-handoff"


def encoded(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


class Credentials(Input):
    credentials: dict = Field(repr=False)


class PrivateHandoff:
    def __init__(self, setups, grants):
        if grants.accounts is not setups.accounts:
            raise ValueError("Private handoff requires matching account authority")
        self.setups = setups
        setups.oauth_grants = grants

    def prepare(
        self,
        actor,
        workspace,
        setup_id,
        recipient_id,
        recipient_public_key,
        acknowledge_provider_access,
        *,
        authorization,
        access_token,
    ):
        # Validate only bounded public material; errors must not echo caller input.
        try:
            if (
                acknowledge_provider_access is not True
                or not isinstance(recipient_id, str)
                or re.fullmatch(r"[A-Za-z0-9_-]{43}", recipient_id) is None
                or not isinstance(recipient_public_key, str)
                or len(recipient_public_key) > 2048
            ):
                raise ValueError()
            public = serialization.load_pem_public_key(recipient_public_key.encode())
            if (
                not isinstance(public, rsa.RSAPublicKey)
                or not 3072 <= public.key_size <= 4096
            ):
                raise ValueError()
        except (ValueError, TypeError):
            raise ServiceError(
                "Confirm provider access and a valid local recipient"
            ) from None
        setup = self.setups.get(actor, workspace, setup_id, authorization=authorization)
        ticket = self.setups.handoff(
            actor,
            workspace,
            setup_id,
            authorization=authorization,
            access_hash=hashlib.sha256(access_token.encode()).hexdigest(),
        )
        payload = dict(
            setup_id=setup_id,
            workspace=workspace,
            product_id=setup["product_id"],
            provider=setup["provider"],
            destination=setup["destination"],
            recipient_id=recipient_id,
            upload_url=self.setups.service.public_url + PATH,
            **ticket,
        )
        key, nonce = secrets.token_bytes(32), secrets.token_bytes(12)
        ciphertext = AESGCM(key).encrypt(nonce, json.dumps(payload).encode(), AAD)
        wrapped = public.encrypt(
            key,
            padding.OAEP(
                mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None
            ),
        )
        return {
            "version": 1,
            "key": encoded(wrapped),
            "nonce": encoded(nonce),
            "ciphertext": encoded(ciphertext),
        }

    def _authorize(self, token):
        with self.setups.service.db() as db:
            ticket, _ = self.setups._ticket(db, token)
            if not db.execute(
                "SELECT 1 FROM provider_setup_mcp_handoffs WHERE token_hash=?",
                (ticket["token_hash"],),
            ).fetchone():
                raise ServiceError("A private MCP handoff is required")

    async def upload(self, request):
        header = request.headers.get("authorization", "")
        token = (
            header.removeprefix("ProviderHandoff ")
            if header.startswith("ProviderHandoff ")
            else ""
        )
        await to_thread(self._authorize, token)
        body = await _body(request, Credentials)
        result = await to_thread(self.setups.accept_handoff, token, body["credentials"])
        return JSONResponse(result)

    def routes(self):
        return [Route(PATH, self.upload, methods=["PUT"])]
