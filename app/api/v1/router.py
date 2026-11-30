"""Every v1 endpoint router, mounted under ``/api/v1``."""

from fastapi import APIRouter

from app.api.v1.endpoints import conversations, demo, sources

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(conversations.router)
api_router.include_router(sources.router)
api_router.include_router(demo.router)
