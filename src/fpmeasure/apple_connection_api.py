"""Private owner/session Apple credential routes; no bearer or MCP equivalent."""

from asyncio import to_thread
from typing import Literal

import anyio
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.accounts import AccountError
from fpmeasure.app_store_connections import AppleConnectionNotFound
from fpmeasure.app_store_jobs import ERRORS
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.service import ServiceError

IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$"


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class DiscoveryInput(Input):
    credentials: dict = Field(repr=False)
    acknowledge_team_key_access: bool


class ReportsInput(DiscoveryInput):
    request_id: str = Field(pattern=IDENTIFIER)


class ConnectionInput(DiscoveryInput):
    expected_revision: int = Field(ge=0)
    request_id: str | None = Field(default=None, pattern=IDENTIFIER)
    report_id: str | None = Field(default=None, pattern=IDENTIFIER)
    variant: Literal["standard", "detailed"] | None = None
    granularity: Literal["DAILY", "WEEKLY", "MONTHLY"] | None = None


class RevisionInput(Input):
    expected_revision: int = Field(ge=1)


class EnabledInput(RevisionInput):
    enabled: bool
    expected_binding_revision: int = Field(ge=1)


class ListInput(Input):
    after: str | None = Field(default=None, pattern=IDENTIFIER)
    limit: int = Field(default=100, ge=1, le=100)


async def _body(request, model):
    if len(await request.body()) > 32768:
        raise ServiceError("Apple connection request exceeds 32 KiB")
    try:
        return model.model_validate(await request.json()).model_dump()
    except (ValueError, UnicodeDecodeError, ValidationError, RecursionError):
        raise ServiceError("Invalid Apple connection fields or types") from None


class AppleConnectionAPI:
    def __init__(self, connections):
        self.connections = connections
        self.limiter = anyio.CapacityLimiter(4)

    def _authorize(self, args):
        with self.connections.service.db() as db:
            self.connections._owner(db, *args)

    async def _args(self, request):
        args = (
            request.state.account_id,
            request.headers.get("x-fpmeasure-workspace", ""),
            request.path_params["product_id"],
        )
        # Check owner/product before parsing private keys or occupying a network
        # slot. Custody also rechecks at every authoritative write/read boundary.
        await to_thread(self._authorize, args)
        return args

    @staticmethod
    def _acknowledge(data):
        if not data.pop("acknowledge_team_key_access"):
            raise ServiceError("Confirm access through this Apple team API key")

    async def index(self, request):
        args = await self._args(request)
        try:
            query = dict(request.query_params)
            if len(query) != len(request.query_params.multi_items()):
                raise ValueError()
            if "limit" in query:
                if not query["limit"].isascii() or not query["limit"].isdigit():
                    raise ValueError()
                query["limit"] = int(query["limit"])
            data = ListInput.model_validate(query).model_dump()
        except (ValueError, ValidationError):
            raise ServiceError("Invalid Apple connection list parameters") from None
        return JSONResponse(
            await to_thread(self.connections.list_connections, *args, **data)
        )

    async def connection(self, request):
        args = (*await self._args(request), request.path_params["source_id"])
        if request.method in ("GET", "HEAD"):
            try:
                return JSONResponse(await to_thread(self.connections.get, *args))
            except AppleConnectionNotFound:
                return JSONResponse({"error": "Apple credentials not configured"}, 404)
        if request.method == "DELETE":
            data = await _body(request, RevisionInput)
            return JSONResponse(
                await to_thread(self.connections.disconnect, *args, **data)
            )
        data = await _body(request, ConnectionInput)
        self._acknowledge(data)
        result = await to_thread(self.connections.connect, *args, **data)
        return JSONResponse(result, 201 if data["expected_revision"] == 0 else 200)

    async def enabled(self, request):
        args = (*await self._args(request), request.path_params["source_id"])
        data = await _body(request, EnabledInput)
        try:
            result = await to_thread(self.connections.set_enabled, *args, **data)
        except AppleDownloadError:
            raise ServiceError(
                "Apple credential encryption key is unavailable"
            ) from None
        return JSONResponse(result)

    async def requests(self, request):
        return await self._discover(request, reports=False)

    async def reports(self, request):
        return await self._discover(request, reports=True)

    async def _discover(self, request, *, reports):
        args = await self._args(request)
        data = await _body(request, ReportsInput if reports else DiscoveryInput)
        self._acknowledge(data)
        try:
            self.limiter.acquire_nowait()
        except anyio.WouldBlock:
            return JSONResponse(
                {
                    "error": "Apple discovery is busy; try again shortly",
                    "error_code": "busy",
                },
                429,
                headers={"Retry-After": "5"},
            )
        try:
            operation = (
                self.connections.discover_reports
                if reports
                else self.connections.discover_requests
            )
            result = await operation(*args, **data)
            return JSONResponse({"reports" if reports else "requests": result})
        except (AccountError, ServiceError):
            raise
        except AppleDownloadError as exc:
            code = exc.code if exc.code in ERRORS else "internal"
            return JSONResponse(
                {
                    "error": (
                        "Apple discovery failed; check key access "
                        "and the selected app or report"
                    ),
                    "error_code": code,
                },
                503 if exc.retryable else 400,
            )
        except Exception:
            # Unexpected provider/library errors must not echo key material or
            # provider bodies through either an HTTP response or a traceback.
            return JSONResponse(
                {"error": "Apple discovery is unavailable", "error_code": "internal"},
                502,
            )
        finally:
            self.limiter.release()

    def routes(self, prefix):
        path = prefix + "/products/{product_id}/apple-connections"
        return [
            Route(path, self.index),
            Route(path + "/discover-requests", self.requests, methods=["POST"]),
            Route(path + "/discover-reports", self.reports, methods=["POST"]),
            Route(path + "/{source_id}/enabled", self.enabled, methods=["PUT"]),
            Route(
                path + "/{source_id}", self.connection, methods=["GET", "PUT", "DELETE"]
            ),
        ]
