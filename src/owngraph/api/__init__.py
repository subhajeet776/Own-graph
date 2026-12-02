"""Read-only FastAPI service for OwnGraph."""

from .app import app, create_app

__all__ = ["app", "create_app"]
