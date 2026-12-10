from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

from api import handlers
from api.auth import LoginMiddleware
from api.redact import PublicJSONResponse
from api.routers import accounts, data_sources, insights, models, sessions, system, workspace
from shared.users import multi_user_enabled


async def _http_error(_: Request, exc: HTTPException) -> PublicJSONResponse:
    return PublicJSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await handlers.startup_defaults()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="AurigaSQL BFF", version="0.1.0", lifespan=lifespan, default_response_class=PublicJSONResponse)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_middleware(LoginMiddleware)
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
    return app


app = create_app()
