"""Private owner/session routes for the optional Google Analytics connection; no bearer or MCP equivalent."""

from asyncio import to_thread

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.provider_login import LoginAPI, request_scope
from fpmeasure.service import ServiceError


class ConnectInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    property_id: str
    credentials: dict | None = Field(repr=False)
    expected_revision: int = Field(ge=0)


class ChooseInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    property_id: str
    expected_revision: int = Field(ge=0)


class RevisionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    expected_revision: int = Field(ge=1)


async def _body(request, model):
    if len(await request.body()) > 70_000:
        raise ServiceError("Google Analytics connection request is too large")
    try:
        return model.model_validate(await request.json()).model_dump()
    except (ValueError, UnicodeDecodeError, ValidationError, RecursionError):
        raise ServiceError("Invalid Google Analytics connection fields or types") from None


class AnalyticsConnectionAPI:
    def __init__(self, connections, login=None):
        self.connections, self.login = connections, login

    async def connection(self, request):
        args = request_scope(request)
        # Check the owner before parsing a key or contacting Google.
        current = await to_thread(self.connections.get, *args)
        if request.method in ("GET", "HEAD"):
            available = self.login is not None and self.login.available(args[1])
            return JSONResponse(current | {"google_login": available})
        if request.method == "DELETE":
            data = await _body(request, RevisionInput)
            return JSONResponse(await to_thread(lambda: self.connections.disconnect(*args, **data)))
        data = await _body(request, ConnectInput)
        result = await to_thread(lambda: self.connections.connect(*args, **data))
        return JSONResponse(result, 201 if data["expected_revision"] == 0 else 200)

    def routes(self, prefix):
        path = prefix + "/products/{product_id}/analytics-connection"
        routes = [Route(path, self.connection, methods=["GET", "PUT", "DELETE"])]
        if self.login is not None:
            routes += LoginAPI(self.login, ChooseInput, _body).routes(path, prefix + "/analytics-login/complete")
        return routes
