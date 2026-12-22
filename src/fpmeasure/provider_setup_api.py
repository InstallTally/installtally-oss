"""Private owner-session transport for resumable provider setup."""

from asyncio import to_thread
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.service import ServiceError


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Start(Input):
    provider: Literal["app_store", "google_play"]


class Revision(Input):
    expected_revision: int = Field(ge=1)


class Approval(Input):
    acknowledge_provider_access: Literal[True]
    expected_revision: int | None = Field(default=None, ge=1)


class Method(Revision):
    method: Literal["existing", "guided", "assisted"]


class Step(Revision):
    step_id: str = Field(pattern=r"^[a-z_]{1,40}$")


class Background(Input):
    expected_revision: int = Field(ge=1)
    enabled: bool
    acknowledge_background_setup: bool = False
    bucket: str | None = None


class Upload(Input):
    handoff_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$", repr=False)
    credentials: dict = Field(repr=False)


async def _body(request, model):
    if len(await request.body()) > 40000:
        raise ServiceError("Provider setup request exceeds its size limit")
    try:
        return model.model_validate(await request.json()).model_dump()
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ServiceError("Invalid provider setup fields or types") from None


class ProviderSetupAPI:
    def __init__(self, setups):
        self.setups = setups

    def _args(self, request):
        actor = request.state.account_id
        workspace = request.headers.get("x-fpmeasure-workspace", "")
        product_id = request.path_params["product_id"]
        with self.setups.service.db() as db:
            self.setups._owner(db, actor, workspace)
            self.setups.service._product(db, workspace, product_id)
            setup_id = request.path_params.get("setup_id")
            if setup_id is not None:
                row = self.setups._row(db, actor, workspace, setup_id)
                if row["product_id"] != product_id:
                    raise ServiceError("Provider setup not found for this product")
        return actor, workspace, setup_id or product_id

    async def start(self, request):
        args = await to_thread(self._args, request)
        if request.method == "GET":
            return JSONResponse({"setups": await to_thread(self.setups.list_for_product, *args)})
        data = await _body(request, Start)
        return JSONResponse(await to_thread(self.setups.start, *args, **data))

    async def setup(self, request):
        args = await to_thread(self._args, request)
        if request.method == "DELETE":
            data = await _body(request, Revision)
            result = await to_thread(self.setups.cancel, *args, **data)
        else:
            result = await to_thread(self.setups.get, *args)
        return JSONResponse(result)

    async def handoff(self, request):
        args = await to_thread(self._args, request)
        data = await _body(request, Approval)
        return JSONResponse(await to_thread(self.setups.handoff, *args, expected_revision=data["expected_revision"]))

    async def method(self, request):
        args = await to_thread(self._args, request)
        data = await _body(request, Method)
        return JSONResponse(await to_thread(self.setups.select_method, *args, **data))

    async def guide(self, request):
        args = await to_thread(self._args, request)
        if request.method == "POST":
            data = await _body(request, Step)
            return JSONResponse(await to_thread(self.setups.acknowledge_step, *args, **data))
        return JSONResponse(await to_thread(self.setups.guide, *args))

    async def credentials(self, request):
        args = await to_thread(self._args, request)
        data = await _body(request, Upload)
        return JSONResponse(
            await to_thread(
                self.setups.accept_handoff,
                data["handoff_token"],
                data["credentials"],
                expected_context=args,
            )
        )

    async def background(self, request):
        args = await to_thread(self._args, request)
        if self.setups.automation is None:
            raise ServiceError("Server-owned provider setup is not enabled")
        data = await _body(request, Background)
        return JSONResponse(await to_thread(self.setups.automation.configure, *args, **data))

    def routes(self, prefix):
        base = prefix + "/products/{product_id}/provider-setups"
        detail = base + "/{setup_id}"
        return [
            Route(base, self.start, methods=["GET", "POST"]),
            Route(detail, self.setup, methods=["GET", "DELETE"]),
            Route(detail + "/handoff", self.handoff, methods=["POST"]),
            Route(detail + "/credentials", self.credentials, methods=["PUT"]),
            Route(detail + "/background", self.background, methods=["POST"]),
            Route(detail + "/method", self.method, methods=["POST"]),
            Route(detail + "/guide", self.guide, methods=["GET", "POST"]),
        ]
