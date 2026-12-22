"""Database repository interface for document metadata, pages, and visual assets."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class DocumentRepository(ABC):
    """Abstract contract implemented by SQLite and DynamoDB repositories."""

    @abstractmethod
    def init_db(self) -> None:
        """Ensure required tables, indexes, or schema structures exist."""

    @abstractmethod
    def save_document(self, document_data: dict[str, Any]) -> dict[str, Any]:
        """Persist a new document record and return the saved record."""

    @abstractmethod
    def save_document_pages(
        self, document_id: str, pages: list[dict[str, Any]]
    ) -> None:
        """Persist page-level extracted text records for a document."""

    @abstractmethod
    def save_document_assets(
        self, document_id: str, assets: list[dict[str, Any]]
    ) -> None:
        """Persist visual asset metadata (page snapshots, embedded/reference images)."""

    @abstractmethod
    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        """Fetch a single document record by ID, or None if not found."""

    @abstractmethod
    def get_document_pages(self, doc_id: str) -> list[dict[str, Any]]:
        """Return page-level records for a document ordered by page_number."""

    @abstractmethod
    def get_document_assets(self, doc_id: str) -> list[dict[str, Any]]:
        """Return visual asset records associated with a document."""

    @abstractmethod
    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        """Return a single visual asset record by asset_id, or None."""

    @abstractmethod
    def list_documents(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """Return uploaded documents ordered newest first."""

    @abstractmethod
    def search_documents(
        self, keywords: list[str], mode: str = "all"
    ) -> list[dict[str, Any]]:
        """Search documents whose filename or extracted text match the keywords."""

    @abstractmethod
    def delete_document(self, doc_id: str) -> bool:
        """Delete a document record by ID. Returns True if a row was removed."""

    @abstractmethod
    def get_statistics(self) -> dict[str, Any]:
        """Return aggregate document counts, sizes, page totals, and type breakdown."""
