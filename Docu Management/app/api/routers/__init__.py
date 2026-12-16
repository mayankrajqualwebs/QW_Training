"""
API Routers Package
===================
Exposes all modular route definitions for registration into the FastAPI application.
"""

from app.api.routers.analytics import router as analytics_router
from app.api.routers.api_keys import router as api_keys_router
from app.api.routers.auth import router as auth_router
from app.api.routers.files import router as files_router
from app.api.routers.health import router as health_router
from app.api.routers.organizations import router as organizations_router
from app.api.routers.projects import router as projects_router
from app.api.routers.usage import router as usage_router
from app.controllers.admin_controller import router as admin_router
from app.api.routers.user_api_keys import router as user_api_keys_router
from app.api.routers.pipeline_debug import router as pipeline_debug_router
from app.api.routers.pdf_edit import router as pdf_edit_router
from app.api.routers.templates import router as templates_router
from app.api.routers.completion_sessions import router as completion_sessions_router

__all__ = [
    "analytics_router",
    "api_keys_router",
    "auth_router",
    "files_router",
    "health_router",
    "organizations_router",
    "projects_router",
    "usage_router",
    "admin_router",
    "user_api_keys_router",
    "pipeline_debug_router",
    "pdf_edit_router",
    "templates_router",
    "completion_sessions_router",
]
