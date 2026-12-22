"""Flask application entry point and factory for the Document Search Platform."""

from __future__ import annotations

import logging
import os
from urllib.parse import urlencode
from typing import Any

from flask import Flask, jsonify, request, session
from werkzeug.exceptions import RequestEntityTooLarge

from config import get_config
from database import get_database_repository
from database.healthcare_db import DEPARTMENTS, DOCUMENT_CATEGORIES, DOCTORS_BY_DEPARTMENT, HealthcareRepository, has_permission
from routes import api_bp, auth_bp, web_bp
from routes.auth import csrf_token, current_user, dashboard_url_for, module_name, user_permissions, validate_csrf
from services import build_document_service

logger = logging.getLogger(__name__)


def _configure_logging(level_name: str) -> None:
    """Configure consistent application-wide logging."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )
    else:
        root_logger.setLevel(level)


def create_app(
    config_name: str | None = None,
    config_overrides: dict[str, Any] | None = None,
) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__)
    app.config.from_object(get_config(config_name))

    if config_overrides:
        app.config.update(config_overrides)

    _validate_production_config(app)

    _configure_logging(str(app.config.get("LOG_LEVEL", "INFO")))

    # Initialize configured repository (SQLite locally, DynamoDB for AWS) and services.
    repository = get_database_repository(app.config)
    repository.init_db()
    document_service = build_document_service(app.config, repository)

    healthcare_repository = HealthcareRepository(str(app.config["SQLITE_DB_PATH"]))
    healthcare_repository.init_db()
    if app.config.get("SEED_DEMO_DATA"):
        if app.config.get("FLASK_ENV") == "production":
            raise RuntimeError("SEED_DEMO_DATA must not be enabled in production.")
        healthcare_repository.seed_demo_data()

    app.extensions["repository"] = repository
    app.extensions["healthcare_repository"] = healthcare_repository
    app.extensions["document_service"] = document_service

    app.register_blueprint(auth_bp)
    app.register_blueprint(web_bp)
    app.register_blueprint(api_bp)

    @app.before_request
    def _csrf_protection():
        if request.endpoint in {"auth.login", "web.health_check"}:
            return None
        if session.get("user_id") and not validate_csrf():
            return jsonify({"error": "Invalid or missing CSRF token."}), 400
        return None

    @app.context_processor
    def _healthcare_context():
        user = current_user()
        role = (user or {}).get("role", "")
        # Booking entry point per module; roles that cannot book (doctor and
        # other clinical staff) get no booking link anywhere in the UI.
        if role == "patient":
            booking_path, can_book = "/patient/appointments", True
        elif role == "admin":
            booking_path, can_book = "/admin/appointments", True
        elif role in {"", "receptionist"}:
            booking_path, can_book = "/book-appointment", True
        else:
            booking_path, can_book = "", False
        booking_url = f"{booking_path}#book" if booking_path else ""

        def booking_url_for(department: str = "", doctor_name: str = "") -> str:
            """Booking link that auto-populates the clicked department
            (and preferred doctor) in the Book Appointment form."""
            if not booking_path:
                return ""
            aliases = {"Emergency Medicine": "Emergency", "General Surgery": "Surgery"}
            department = aliases.get(department, department)
            params = {}
            if department in DEPARTMENTS:
                params["department"] = department
            if doctor_name:
                params["doctor_name"] = doctor_name
            query = f"?{urlencode(params)}" if params else ""
            return f"{booking_path}{query}#book"
        pending_appointments = 0
        if role in {"admin", "doctor", "receptionist"}:
            try:
                pending_appointments = healthcare_repository.appointment_stats()["pending"]
            except Exception:
                pending_appointments = 0
        return {
            "current_user": user,
            "csrf_token": csrf_token(),
            "document_categories": DOCUMENT_CATEGORIES,
            "departments": DEPARTMENTS,
            "doctors_by_department": DOCTORS_BY_DEPARTMENT,
            "hospital_name": app.config.get("HOSPITAL_NAME", "CityCare Hospital"),
            "can": lambda permission: has_permission(user, permission),
            "module_name": module_name(user) if user else "",
            "user_permissions": user_permissions(user),
            "dashboard_url": dashboard_url_for(user) if user else "/login",
            "booking_url": booking_url,
            "booking_url_for": booking_url_for,
            "can_book": can_book,
            "pending_appointments_count": pending_appointments,
        }

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    _register_error_handlers(app)

    logger.info(
        "Initialized %s (database=%s, storage=%s, max_upload_mb=%s)",
        app.config.get("APP_NAME", "DocuSearch Platform"),
        app.config.get("DATABASE_BACKEND"),
        app.config.get("STORAGE_BACKEND"),
        round(int(app.config.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024)) / (1024 * 1024)),
    )
    return app


def _validate_production_config(app: Flask) -> None:
    env = str(app.config.get("FLASK_ENV") or os.environ.get("FLASK_ENV", "development")).lower()
    # Flask stores ENV differently across versions; config class is authoritative here.
    is_production = app.config.get("DEBUG") is False and not app.config.get("TESTING") and os.environ.get("FLASK_ENV", "").lower() == "production"
    if not is_production:
        return
    secret = str(app.config.get("SECRET_KEY", ""))
    if len(secret) < 32 or secret == "dev-local-secret-change-in-production":
        raise RuntimeError("Production requires a strong SECRET_KEY of at least 32 characters.")
    if app.config.get("SEED_DEMO_DATA"):
        raise RuntimeError("SEED_DEMO_DATA must not be enabled in production.")
    if not app.config.get("SESSION_COOKIE_SECURE"):
        app.logger.warning("SESSION_COOKIE_SECURE is false in production; enable it behind HTTPS.")


def _register_error_handlers(app: Flask) -> None:
    """Register consistent error handlers for API and web routes."""

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_error: RequestEntityTooLarge):
        max_mb = round(
            int(app.config.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024)) / (1024 * 1024)
        )
        message = f"File exceeds the maximum allowed upload size of {max_mb} MB."
        logger.warning("Rejected oversized request on %s: %s", request.path, message)
        return jsonify({"error": message}), 413

    @app.errorhandler(404)
    def handle_not_found(_error: Exception):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Requested API endpoint was not found."}), 404
        return jsonify({"error": "Resource not found."}), 404

    @app.errorhandler(500)
    def handle_internal_error(error: Exception):
        logger.exception("Unhandled server error on %s: %s", request.path, error)
        return (
            jsonify(
                {"error": "An unexpected server error occurred. Please try again."}
            ),
            500,
        )


if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    application.run(host=host, port=port, debug=bool(application.config.get("DEBUG", False)))
