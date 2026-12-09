import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.app.api.admin import router as admin_router
from backend.app.api.auth import router as auth_router
from backend.app.api.catalog import router as catalog_router
from backend.app.api.documents import router as documents_router
from backend.app.api.health import router as health_router
from backend.app.api.integrations import router as integrations_router
from backend.app.api.logistics import router as logistics_router
from backend.app.api.operations import router as operations_router
from backend.app.api.procurement import router as procurement_router
from backend.app.api.reference import router as reference_router
from backend.app.api.reporting import router as reporting_router
from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(
        title="TradeFlow Automation Platform",
        version="0.3.0",
        description=(
            "Organization-scoped Phase 4 backend with document processing. "
            "Future trade permissions do not imply operational modules."
        ),
        docs_url="/docs" if settings.expose_api_docs else None,
        openapi_url="/openapi.json" if settings.expose_api_docs else None,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-ID"],
        )

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        correlation_id = request.headers.get("X-Correlation-ID", "")
        if (
            not correlation_id
            or len(correlation_id) > 64
            or not correlation_id.isascii()
            or not correlation_id.isprintable()
        ):
            correlation_id = str(uuid.uuid4())
        request.state.correlation_id = correlation_id
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id
        return response

    @app.exception_handler(IntegrityError)
    async def integrity_error(request: Request, exc: IntegrityError):
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "resource_conflict",
                    "message": "resource conflicts with an existing record",
                    "correlation_id": request.state.correlation_id,
                }
            },
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        codes = {
            401: "unauthenticated",
            403: "forbidden",
            404: "not_found",
            409: "resource_conflict",
            422: "validation_error",
            503: "unavailable",
        }
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": codes.get(exc.status_code, "request_error"),
                    "message": str(exc.detail),
                    "correlation_id": request.state.correlation_id,
                }
            },
            headers=exc.headers,
        )

    @app.exception_handler(OperationalError)
    async def database_error(request: Request, exc: OperationalError):
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "database_unavailable",
                    "message": "database unavailable",
                    "correlation_id": request.state.correlation_id,
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "invalid request",
                    "correlation_id": request.state.correlation_id,
                }
            },
        )

    app.include_router(health_router)
    app.include_router(health_router, prefix="/api/v1", include_in_schema=False)
    app.include_router(auth_router)
    app.include_router(admin_router)
    app.include_router(catalog_router)
    app.include_router(reference_router)
    app.include_router(documents_router)
    app.include_router(integrations_router)
    app.include_router(procurement_router)
    app.include_router(logistics_router)
    app.include_router(reporting_router)
    app.include_router(operations_router)
    return app


app = create_app()
