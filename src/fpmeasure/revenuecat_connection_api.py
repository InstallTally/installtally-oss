"""Private owner/session routes for the RevenueCat connection; no bearer or MCP equivalent."""

from asyncio import to_thread

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.provider_login import request_scope
from fpmeasure.service import ServiceError


class ConnectInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    project_id: str
    api_key: str = Field(repr=False)
    expected_revision: int = Field(ge=0)
    acknowledge_read_access: bool
    include_ios: bool = False


class RevisionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    expected_revision: int = Field(ge=1)


async def _body(request, model):
    if len(await request.body()) > 8192:
        raise ServiceError("RevenueCat connection request exceeds 8 KiB")
    try:
        return model.model_validate(await request.json()).model_dump()
    except (ValueError, UnicodeDecodeError, ValidationError, RecursionError):
        raise ServiceError("Invalid RevenueCat connection fields or types") from None


class RevenueCatConnectionAPI:
    def __init__(self, connections):
        self.connections = connections

    async def connection(self, request):
        args = request_scope(request)
        # Check the owner before parsing a key or contacting RevenueCat.
        current = await to_thread(self.connections.get, *args)
        if request.method in ("GET", "HEAD"):
            return JSONResponse(current)
        if request.method == "DELETE":
            data = await _body(request, RevisionInput)
            return JSONResponse(await to_thread(lambda: self.connections.disconnect(*args, **data)))
        data = await _body(request, ConnectInput)
        if not data.pop("acknowledge_read_access"):
            raise ServiceError("Confirm that InstallTally may read proceeds from this RevenueCat project")
        result = await to_thread(lambda: self.connections.connect(*args, **data))
        return JSONResponse(result, 201 if data["expected_revision"] == 0 else 200)

    def routes(self, prefix):
        return [Route(prefix + "/products/{product_id}/revenuecat-connection", self.connection, methods=["GET", "PUT", "DELETE"])]
