"""Private owner/session routes for optional Google Play sales; no bearer or MCP equivalent."""

from asyncio import to_thread

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.service import ServiceError


class RevisionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    expected_revision: int = Field(ge=0)


class PlaySalesAPI:
    def __init__(self, connections):
        self.connections = connections

    async def connection(self, request):
        args = (
            request.state.account_id,
            request.headers.get("x-fpmeasure-workspace", ""),
            request.path_params["product_id"],
        )
        # Check the owner before reading the request or contacting Google.
        current = await to_thread(self.connections.get, *args)
        if request.method in ("GET", "HEAD"):
            return JSONResponse(current)
        try:
            data = RevisionInput.model_validate(await request.json()).model_dump()
        except (ValueError, UnicodeDecodeError, ValidationError, RecursionError):
            raise ServiceError("Invalid Google Play sales fields or types") from None
        if request.method == "DELETE":
            return JSONResponse(await to_thread(lambda: self.connections.disconnect(*args, **data)))
        result = await to_thread(lambda: self.connections.connect(*args, **data))
        return JSONResponse(result, 201 if data["expected_revision"] == 0 else 200)

    def routes(self, prefix):
        return [Route(prefix + "/products/{product_id}/google-play-sales", self.connection, methods=["GET", "PUT", "DELETE"])]
