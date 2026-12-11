"""Takt FastAPI application package."""

from backend.app.api.main import app
from backend.app.api.routes import router

__all__ = ["app", "router"]
