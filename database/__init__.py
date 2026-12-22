"""Database package exposing repository factory helpers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from database.base import DocumentRepository
from database.dynamodb_db import DynamoDBDocumentRepository
from database.sqlite_db import SQLiteDocumentRepository


def get_database_repository(config: Mapping[str, Any]) -> DocumentRepository:
    """Instantiate the configured DocumentRepository (sqlite or dynamodb)."""
    backend = str(config.get("DATABASE_BACKEND", "sqlite")).strip().lower()

    if backend == "sqlite":
        return SQLiteDocumentRepository(db_path=str(config["SQLITE_DB_PATH"]))
    if backend == "dynamodb":
        return DynamoDBDocumentRepository(
            table_name=str(config.get("DYNAMODB_TABLE_NAME", "")),
            region_name=str(config.get("AWS_REGION", "us-east-1")),
        )

    raise ValueError(
        f"Unsupported DATABASE_BACKEND '{backend}'. Expected 'sqlite' or 'dynamodb'."
    )
