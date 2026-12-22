"""Service layer exports and composition helper."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from database.base import DocumentRepository
from services.document_service import (
    DocumentNotFoundError,
    DocumentProcessingError,
    DocumentService,
    DocumentValidationError,
)
from services.extraction_service import TextExtractionService
from services.search_service import KeywordSearchService
from services.storage_service import get_storage_service


def build_document_service(
    config: Mapping[str, Any], repository: DocumentRepository
) -> DocumentService:
    """Wire together storage, extraction, search, and repository services."""
    storage_service = get_storage_service(config)
    extraction_service = TextExtractionService()
    search_service = KeywordSearchService(repository=repository)
    allowed_extensions = set(
        config.get("ALLOWED_EXTENSIONS", {"pdf", "txt", "png", "jpg", "jpeg", "webp"})
    )
    max_content_length = int(config.get("MAX_CONTENT_LENGTH", 10 * 1024 * 1024))

    return DocumentService(
        repository=repository,
        storage=storage_service,
        extractor=extraction_service,
        search_service=search_service,
        allowed_extensions=allowed_extensions,
        max_content_length=max_content_length,
    )


__all__ = [
    "DocumentNotFoundError",
    "DocumentProcessingError",
    "DocumentService",
    "DocumentValidationError",
    "build_document_service",
]
