"""HAVEN Trade AI v3 and the WeaveAI v2 comparison API."""

import logging
import sys
from pathlib import Path

from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware


logging.basicConfig(level=logging.INFO)

# Support both the legacy backend-directory launch and the package entry point.
backend_dir = Path(__file__).resolve().parent
if __package__:
    sys.path.append(str(backend_dir))
else:
    sys.path.append(str(backend_dir.parent))

from backend.routers.v3 import router as v3_router
from backend.routers.v2 import router as v2_router
from backend.routers.capabilities import capabilities
from backend.routers.v3.product_workspace import router as workspace_router
from backend.routers.v3.authenticated_reviews import router as review_router
from backend.routers.v3.official_policy_data import router as official_policy_router
from backend.routers.v3.policy_releases import router as policy_release_router
from backend.routers.v3.trade_ai import router as trade_ai_router
from backend.routers.v3.personal_providers import router as personal_provider_router
from backend.routers.v3.workspace_security import protect_workspace


def read_root():
    """List the current API and the v2 comparison entry point."""
    return {
        "message": "HAVEN Trade AI API",
        "version": "3.0.0",
        "api": {
            "capabilities": "/capabilities",
            "v2": "/api/v2/market-insight/health",
            "v3": "/api/v3/trade/policies",
        },
    }


def health_check():
    """Process liveness. v2_available denotes a mounted router, not AI readiness."""
    return {
        "status": "healthy",
        "version": "3.0.0",
        "v2_available": True,
    }


def create_app() -> FastAPI:
    application = FastAPI(
        title="HAVEN Trade AI API",
        description="Deterministic trade decision API. Legacy v2 is available for comparison.",
        version="3.0.0",
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://172.20.10.6:3000",
            "http://8.134.84.154:3000",
            "http://8.134.100.38:3000",
            "http://192.168.43.4:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(v2_router)
    application.include_router(v3_router)
    for workspace_routes in (workspace_router, review_router, official_policy_router, policy_release_router, trade_ai_router, personal_provider_router):
        application.include_router(workspace_routes, dependencies=[Depends(protect_workspace)])
    application.add_api_route("/", read_root, methods=["GET"], tags=["General"])
    application.add_api_route("/health", health_check, methods=["GET"], tags=["General"])
    application.add_api_route("/capabilities", capabilities, methods=["GET"], tags=["General"])
    return application


app = create_app()
