"""Application configuration for the Document Search Platform.

Supports local development (SQLite + local filesystem) and future AWS deployment
(Amazon S3 + Amazon DynamoDB) via environment variables without hardcoding credentials.
"""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    # python-dotenv is optional during initial setup; environment variables still work.
    pass


BASE_DIR = Path(__file__).resolve().parent


class BaseConfig:
    """Shared base configuration across environments."""

    APP_NAME = os.environ.get("APP_NAME", "MedVault Hospital Records")
    HOSPITAL_NAME = os.environ.get("HOSPITAL_NAME", "CityCare Hospital")
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-local-secret-change-in-production")

    # Pluggable backend selectors: local/sqlite for dev, s3/dynamodb for AWS.
    STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "local").strip().lower()
    DATABASE_BACKEND = os.environ.get("DATABASE_BACKEND", "sqlite").strip().lower()

    # Local storage & SQLite paths.
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", str(BASE_DIR / "uploads"))
    SQLITE_DB_PATH = os.environ.get(
        "SQLITE_DB_PATH", str(BASE_DIR / "database" / "documents.db")
    )

    # Upload limits and allowed formats (10 MB default; PDF, TXT, and Reference Images).
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_CONTENT_LENGTH_MB", "10")) * 1024 * 1024
    ALLOWED_EXTENSIONS = {"pdf", "txt", "png", "jpg", "jpeg", "webp"}
    IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").strip().upper()

    # AWS configuration (credentials must come from IAM role, AWS CLI, or env vars).
    AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
    S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "")
    S3_KEY_PREFIX = os.environ.get("S3_KEY_PREFIX", "documents/")
    DYNAMODB_TABLE_NAME = os.environ.get(
        "DYNAMODB_TABLE_NAME", "document_search_documents"
    )

    JSON_SORT_KEYS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").strip().lower() == "true"
    PERMANENT_SESSION_LIFETIME = int(os.environ.get("SESSION_LIFETIME_MINUTES", "480")) * 60
    SEED_DEMO_DATA = os.environ.get("SEED_DEMO_DATA", "false").strip().lower() == "true"
    MAX_PDF_PAGES = int(os.environ.get("MAX_PDF_PAGES", "200"))
    MAX_VISUAL_ASSETS = int(os.environ.get("MAX_VISUAL_ASSETS", "300"))
    MAX_IMAGE_PIXELS = int(os.environ.get("MAX_IMAGE_PIXELS", "40000000"))
    MAX_EXTRACTED_CHARS = int(os.environ.get("MAX_EXTRACTED_CHARS", "2000000"))


class DevelopmentConfig(BaseConfig):
    """Local development configuration using SQLite and local uploads/ storage."""

    DEBUG = True
    TESTING = False


class TestingConfig(BaseConfig):
    """Isolated test configuration."""

    DEBUG = False
    TESTING = True
    STORAGE_BACKEND = "local"
    DATABASE_BACKEND = "sqlite"


class ProductionConfig(BaseConfig):
    """Production configuration suitable for AWS EC2 deployment."""

    DEBUG = False
    TESTING = False


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}


def get_config(env_name: str | None = None) -> type[BaseConfig]:
    """Return the configuration class matching the requested environment name."""
    target_env = (env_name or os.environ.get("FLASK_ENV", "development")).strip().lower()
    if target_env not in CONFIG_MAP:
        raise ValueError(f"Unsupported FLASK_ENV '{target_env}'. Expected development, testing, or production.")
    return CONFIG_MAP[target_env]
