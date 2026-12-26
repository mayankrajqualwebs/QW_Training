"""
Document Completion Studio — Standalone FastAPI Entrypoint
========================================================
Runs completely independently of the Main Document Management backend.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routers.auth import router as auth_router
from app.api.routers.completion_sessions import router as completion_sessions_router
from app.api.routers.files import file_detail_router, router as files_router
from app.api.routers.health import router as health_router
from app.api.routers.shares import router as shares_router
from app.api.routers.studio_resources import router as studio_resources_router
from app.api.routers.templates import router as templates_router
from app.api.routers.users import router as users_router
from app.core.config import settings
from app.db.client import prisma
from app.services.ai.gemini_service import gemini_service


@asynccontextmanager
async def lifespan(app: FastAPI):
    await prisma.connect()
    gemini_service.startup()
    try:
        yield
    finally:
        gemini_service.shutdown()
        await prisma.disconnect()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    debug=settings.DEBUG,
    description="Standalone Document Completion Studio API.",
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", tags=["Root"])
async def root():
    return {
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": "/docs",
    }


app.include_router(health_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(shares_router)
app.include_router(studio_resources_router)
app.include_router(files_router)
app.include_router(file_detail_router)
app.include_router(templates_router)
app.include_router(completion_sessions_router)
