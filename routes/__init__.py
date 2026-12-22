"""Route blueprints package."""

from routes.api_routes import api_bp
from routes.auth import auth_bp
from routes.web_routes import web_bp

__all__ = ["api_bp", "auth_bp", "web_bp"]
