import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from api import handlers
from api.auth import LoginMiddleware
from api.frontend import frontend_files, mount_frontend
from api.redact import PublicJSONResponse
from api.routers import accounts, data_sources, insights, models, sessions, system, workspace
from shared.users import multi_user_enabled


async def _http_error(_: Request, exc: HTTPException) -> PublicJSONResponse:
    return PublicJSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if multi_user_enabled():
        # libpq fills in a missing password from these, so one person's connection could use the server's.
        os.environ.pop("PGPASSWORD", None)
        os.environ["PGPASSFILE"] = os.devnull
    await handlers.startup_defaults()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="AurigaSQL BFF", version="0.1.0", lifespan=lifespan, default_response_class=PublicJSONResponse)
    app.add_exception_handler(HTTPException, _http_error)
    public_files = frontend_files() if multi_user_enabled() else frozenset()
    app.add_middleware(LoginMiddleware, public_files=public_files)
    if not multi_user_enabled():
        # In multi-user mode the page and the API share one address, so no other origin is allowed.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "null"],
            allow_methods=["*"],
            allow_headers=["*"],
            allow_credentials=False,
        )
    app.include_router(accounts.router)
    app.include_router(system.router)
    app.include_router(models.router)
    app.include_router(data_sources.router)
    app.include_router(sessions.router)
    app.include_router(insights.router)
    app.include_router(workspace.router)
    if public_files:
        mount_frontend(app)  # last: it answers every path the API does not
    return app


app = create_app()
