"""API Gateway HTTP API adapter for the shared FastAPI application."""
from mangum import Mangum

try:
    from app import app
except ModuleNotFoundError:  # Repository-root tests.
    from backend.app import app

handler = Mangum(app, lifespan="off")
