from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.auth import ACCESS_COOKIE, REFRESH_COOKIE, router as auth_router
from app.api.assessment import router as assessment_router
from app.api.evidence import router as evidence_router
from app.api.workspaces import router as graphql_router
from app.assessment.catalog import router as catalog_router, sync_catalog
from app.core.config import Settings
from app.core.security import Unauthenticated, WorkspacePolicy
from app.core.storage import create_storage
from app.evidence.graph_store import create_graph_store


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.storage = create_storage(config)
        app.state.db = create_async_engine(
            config.database_url.get_secret_value(), pool_pre_ping=True, hide_parameters=True,
        )
        try:
            app.state.graph_store = await create_graph_store(config, app.state.db)
            try:
                if config.graph_backend == "neo4j":
                    async with app.state.db.connect() as db:
                        await sync_catalog(db, app.state.graph_store)
                yield
            finally:
                await app.state.graph_store.close()
        finally:
            await app.state.db.dispose()

    app = FastAPI(title="Enterprise LLM Architect", lifespan=lifespan)
    app.state.settings = config
    app.state.policy = WorkspacePolicy()

    @app.exception_handler(Unauthenticated)
    async def handle_auth_error(request: Request, exc: Unauthenticated):
        return JSONResponse({"detail": "Authentication required"}, status_code=401)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        errors = [
            {key: error[key] for key in ("type", "loc", "msg")}
            for error in exc.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.middleware("http")
    async def check_request_origin(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            has_session_cookie = ACCESS_COOKIE in request.cookies or REFRESH_COOKIE in request.cookies
            if (origin is not None or has_session_cookie) and origin not in config.allowed_origins:
                return JSONResponse({"detail": "Request origin is not allowed"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/", "/graphql")):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Last-Event-ID"],
    )
    app.include_router(auth_router)
    app.include_router(evidence_router)
    app.include_router(assessment_router)
    app.include_router(catalog_router)
    app.include_router(graphql_router, prefix="/graphql")

    @app.get("/healthz")
    async def health():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readiness(request: Request):
        try:
            async with request.app.state.db.connect() as db:
                await db.execute(text("SELECT 1 FROM auth_sessions LIMIT 1"))
        except (SQLAlchemyError, OSError, TimeoutError):
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    return app
