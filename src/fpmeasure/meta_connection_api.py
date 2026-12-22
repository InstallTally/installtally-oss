"""Private owner/session routes for the Meta Ads connection; no bearer or MCP equivalent."""

from asyncio import to_thread

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.provider_login import LoginAPI, request_scope
from fpmeasure.service import ServiceError


class ConnectInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ad_account_id: str
    access_token: str = Field(repr=False)
    expected_revision: int = Field(ge=0)
    acknowledge_read_access: bool


class ChooseInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ad_account_id: str
    expected_revision: int = Field(ge=0)


class RevisionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    expected_revision: int = Field(ge=1)


async def _body(request, model):
    if len(await request.body()) > 8192:
        raise ServiceError("Meta connection request exceeds 8 KiB")
    try:
        return model.model_validate(await request.json()).model_dump()
    except (ValueError, UnicodeDecodeError, ValidationError, RecursionError):
        raise ServiceError("Invalid Meta connection fields or types") from None


class MetaConnectionAPI:
    def __init__(self, connections, login=None):
        self.connections, self.login = connections, login

    async def connection(self, request):
        args = request_scope(request)
        if request.method in ("GET", "HEAD"):
            available = self.login is not None and self.login.available(args[1])
            return JSONResponse(await to_thread(self.connections.get, *args) | {"facebook_login": available})
        # Check the owner before parsing a token or contacting Meta.
        await to_thread(self.connections.get, *args)
        if request.method == "DELETE":
            data = await _body(request, RevisionInput)
            return JSONResponse(await to_thread(lambda: self.connections.disconnect(*args, **data)))
        data = await _body(request, ConnectInput)
        if not data.pop("acknowledge_read_access"):
            raise ServiceError("Confirm that InstallTally may read spend from this ad account")
        result = await to_thread(lambda: self.connections.connect(*args, **data))
        return JSONResponse(result, 201 if data["expected_revision"] == 0 else 200)

    def routes(self, prefix):
        path = prefix + "/products/{product_id}/meta-connection"
        routes = [Route(path, self.connection, methods=["GET", "PUT", "DELETE"])]
        if self.login is not None:
            routes += LoginAPI(self.login, ChooseInput, _body).routes(path, prefix + "/meta-login/complete")
        return routes
