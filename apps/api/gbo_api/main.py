"""Application factory. Run with: uvicorn --factory gbo_api.main:create_app"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from gbo_api.config import AuthMode, Environment, Settings
from gbo_api.modules.admin.router import router as admin_router
from gbo_api.modules.agronomy.router import router as agronomy_router
from gbo_api.modules.audit.router import router as audit_router
from gbo_api.modules.crm.router import router as crm_router
from gbo_api.modules.files.router import router as files_router
from gbo_api.modules.health.router import expected_migration_head
from gbo_api.modules.health.router import router as health_router
from gbo_api.modules.identity.authn import OidcVerifier
from gbo_api.modules.identity.router import router as identity_router
from gbo_api.modules.inventory.router import router as inventory_router
from gbo_api.modules.logistics.delivery_router import public_router as public_delivery_router
from gbo_api.modules.logistics.delivery_router import router as delivery_router
from gbo_api.modules.logistics.router import router as logistics_router
from gbo_api.modules.manufacturing.router import router as manufacturing_router
from gbo_api.modules.reports.router import router as reports_router
from gbo_api.modules.sales.router import router as sales_router
from gbo_api.modules.tally.router import router as tally_router
from gbo_api.shared.database import make_engine, make_sessionmaker
from gbo_api.shared.errors import install_error_handlers
from gbo_api.shared.observability import RequestContextMiddleware, configure_logging

API_PREFIX = "/api/v1"
logger = logging.getLogger("gbo.startup")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_json)

    expose_docs = settings.env is not Environment.production
    app = FastAPI(
        title="GBO-IP API",
        version=settings.app_version,
        openapi_url=f"{API_PREFIX}/openapi.json" if expose_docs else None,
        docs_url=f"{API_PREFIX}/docs" if expose_docs else None,
        redoc_url=None,
    )
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    app.state.oidc_verifier = (
        OidcVerifier(settings) if settings.auth_mode is AuthMode.oidc else None
    )
    app.state.migration_head = expected_migration_head(settings)

    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    for router in (
        health_router,
        identity_router,
        audit_router,
        admin_router,
        crm_router,
        sales_router,
        inventory_router,
        logistics_router,
        manufacturing_router,
        agronomy_router,
        reports_router,
        delivery_router,
        files_router,
        tally_router,
        public_delivery_router,
    ):
        app.include_router(router, prefix=API_PREFIX)

    if settings.auth_mode is AuthMode.dev:
        logger.warning(
            "DEVELOPMENT AUTHENTICATION IS ENABLED (X-Dev-Employee-Code). Never use outside development/test.",
            extra={"fields": {"env": settings.env.value}},
        )
    return app
