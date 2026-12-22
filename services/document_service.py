"""Orchestration service coordinating upload validation, extraction, storage, and persistence."""

from __future__ import annotations

import logging
import mimetypes
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from database.base import DocumentRepository
from services.extraction_service import (
    InvalidDocumentContentError,
    TextExtractionError,
    TextExtractionService,
)
from services.search_service import KeywordSearchService
from services.storage_service import StorageService

logger = logging.getLogger(__name__)


class DocumentValidationError(Exception):
    """Raised when an uploaded file fails validation checks."""


class DocumentProcessingError(Exception):
    """Raised when processing or storing a document fails."""


class DocumentNotFoundError(Exception):
    """Raised when a requested document ID does not exist."""


class DocumentService:
    """High-level application service for managing documents and extracted visual assets."""

    def __init__(
        self,
        repository: DocumentRepository,
        storage: StorageService,
        extractor: TextExtractionService,
        search_service: KeywordSearchService,
        allowed_extensions: set[str],
        max_content_length: int = 10 * 1024 * 1024,
    ) -> None:
        self.repository = repository
        self.storage = storage
        self.extractor = extractor
        self.search_service = search_service
        self.allowed_extensions = {ext.lower() for ext in allowed_extensions}
        self.max_content_length = max_content_length

    def is_allowed_filename(self, filename: str) -> bool:
        """Check whether the filename has a permitted extension."""
        if "." not in filename:
            return False
        ext = filename.rsplit(".", 1)[1].lower()
        return ext in self.allowed_extensions

    @staticmethod
    def _sanitize_upload_filename(raw_filename: str) -> tuple[str, str]:
        """Validate filename against path traversal and return (display_name, safe_storage_name)."""
        if "\x00" in raw_filename or ".." in raw_filename.replace("\\", "/").split("/"):
            raise DocumentValidationError(
                "Invalid filename containing path traversal sequence."
            )

        display_name = Path(raw_filename.replace("\\", "/")).name.strip()
        if not display_name or display_name in {".", ".."}:
            raise DocumentValidationError("Please provide a valid filename.")

        ext = Path(display_name).suffix.lower().lstrip(".")
        stem = Path(display_name).stem
        safe_stem = secure_filename(stem) or "document"
        safe_storage_name = f"{safe_stem}.{ext}" if ext else safe_stem
        return display_name, safe_storage_name

    def upload_document(
        self, file_storage: FileStorage | None, reference_text: str = ""
    ) -> dict[str, Any]:
        """Validate, extract text & visual assets, store files, and save metadata."""
        if file_storage is None or not file_storage.filename:
            raise DocumentValidationError(
                "Please choose a PDF, TXT, or reference image file to upload."
            )

        display_filename, safe_storage_name = self._sanitize_upload_filename(
            file_storage.filename
        )
        if not self.is_allowed_filename(display_filename):
            allowed = ", ".join(sorted(f".{ext}" for ext in self.allowed_extensions))
            logger.warning("Rejected unsupported extension for file '%s'", display_filename)
            raise DocumentValidationError(
                f"Unsupported file format. Allowed formats: {allowed}."
            )

        file_bytes = file_storage.read()
        file_size = len(file_bytes)
        if file_size == 0:
            raise DocumentValidationError("Uploaded file is empty.")

        if file_size > self.max_content_length:
            max_mb = round(self.max_content_length / (1024 * 1024))
            logger.warning(
                "Rejected oversized upload '%s' (%d bytes > %d bytes)",
                display_filename,
                file_size,
                self.max_content_length,
            )
            raise DocumentValidationError(
                f"File exceeds the maximum allowed upload size of {max_mb} MB."
            )

        file_type = display_filename.rsplit(".", 1)[1].lower()
        mime_type = {
            "pdf": "application/pdf",
            "txt": "text/plain; charset=utf-8",
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "webp": "image/webp",
        }.get(file_type, "application/octet-stream")

        # Validate content bytes and extract normalized text + visual assets.
        try:
            extraction = self.extractor.extract(
                file_bytes,
                file_type=file_type,
                reference_text=reference_text,
                filename=display_filename,
            )
        except InvalidDocumentContentError as exc:
            logger.warning(
                "Content validation failed for '%s': %s", display_filename, exc
            )
            raise DocumentValidationError(str(exc)) from exc
        except TextExtractionError as exc:
            logger.error(
                "Text extraction failed for '%s': %s", display_filename, exc
            )
            raise DocumentProcessingError(str(exc)) from exc

        document_id = str(uuid.uuid4())
        unique_storage_name = f"{document_id}_{safe_storage_name}"
        stored_keys_for_rollback: list[str] = []

        try:
            storage_key = self.storage.save_bytes(
                content=file_bytes,
                stored_filename=unique_storage_name,
                content_type=mime_type,
            )
            stored_keys_for_rollback.append(storage_key)

            # Persist extracted visual assets (PDF page snapshots, embedded images, reference images).
            asset_records: list[dict[str, Any]] = []
            for idx, asset in enumerate(extraction.assets, start=1):
                if asset.asset_type == "reference_image":
                    # Reuse main stored image file directly so we don't duplicate bytes on disk.
                    asset_storage_key = storage_key
                else:
                    asset_filename = (
                        f"asset_{document_id}_p{asset.page_number}_{idx}.{asset.extension}"
                    )
                    asset_storage_key = self.storage.save_bytes(
                        content=asset.content,
                        stored_filename=asset_filename,
                        content_type=asset.mime_type,
                    )
                    stored_keys_for_rollback.append(asset_storage_key)

                asset_records.append(
                    {
                        "asset_id": str(uuid.uuid4()),
                        "document_id": document_id,
                        "page_number": asset.page_number,
                        "asset_type": asset.asset_type,
                        "storage_key": asset_storage_key,
                        "mime_type": asset.mime_type,
                        "width": asset.width,
                        "height": asset.height,
                        "caption": asset.caption,
                    }
                )
        except Exception as exc:
            logger.exception("Failed to store uploaded file/assets for '%s'", display_filename)
            for key in stored_keys_for_rollback:
                self.storage.delete(key)
            raise DocumentProcessingError(
                f"Failed to store uploaded file: {exc}"
            ) from exc

        upload_timestamp = datetime.now(timezone.utc).isoformat()
        document_record = {
            "document_id": document_id,
            "filename": display_filename,
            "storage_key": storage_key,
            "file_type": file_type,
            "mime_type": mime_type,
            "file_size": file_size,
            "page_count": extraction.page_count,
            "word_count": extraction.word_count,
            "char_count": extraction.char_count,
            "extracted_text": extraction.text,
            "storage_backend": self.storage.backend_name,
            "status": extraction.status,
            "upload_timestamp": upload_timestamp,
        }

        try:
            saved = self.repository.save_document(document_record)
            self.repository.save_document_pages(
                document_id,
                [
                    {"page_number": p.page_number, "page_text": p.page_text}
                    for p in extraction.pages
                ],
            )
            self.repository.save_document_assets(document_id, asset_records)
        except Exception as exc:
            logger.exception(
                "Database persistence failed for document_id=%s; rolling back stored files",
                document_id,
            )
            for key in stored_keys_for_rollback:
                self.storage.delete(key)
            raise DocumentProcessingError(
                f"Failed to save document metadata: {exc}"
            ) from exc

        logger.info(
            "Document upload complete: document_id=%s filename=%s file_type=%s size=%d words=%d assets=%d",
            document_id,
            display_filename,
            file_type,
            file_size,
            extraction.word_count,
            len(asset_records),
        )
        public = self._public_metadata(saved)
        public["asset_count"] = len(asset_records)
        return public

    def list_documents(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """List stored documents without returning full extracted text payloads."""
        return self.repository.list_documents(limit=limit, offset=offset)

    def get_document(self, doc_id: str) -> dict[str, Any]:
        """Return full document record including extracted text and visual assets."""
        doc = self.repository.get_document(doc_id)
        if doc is None:
            raise DocumentNotFoundError(f"Document '{doc_id}' was not found.")
        assets = self.repository.get_document_assets(doc_id)
        doc["assets"] = [
            {
                **asset,
                "url": f"/documents/{doc_id}/assets/{asset['asset_id']}",
            }
            for asset in assets
        ]
        return doc

    def get_document_file(self, doc_id: str) -> tuple[dict[str, Any], bytes]:
        """Return document metadata alongside raw file bytes for download."""
        doc = self.get_document(doc_id)
        try:
            file_bytes = self.storage.read_bytes(doc["storage_key"])
        except FileNotFoundError as exc:
            logger.error(
                "Stored file missing for document_id=%s storage_key=%s",
                doc_id,
                doc["storage_key"],
            )
            raise DocumentNotFoundError(
                "Original file is no longer available in storage."
            ) from exc
        return doc, file_bytes

    def get_asset_file(self, doc_id: str, asset_id: str) -> tuple[dict[str, Any], bytes]:
        """Return visual asset metadata and image bytes for preview rendering."""
        asset = self.repository.get_asset(asset_id)
        if asset is None or asset.get("document_id") != doc_id:
            raise DocumentNotFoundError(f"Visual asset '{asset_id}' was not found.")
        try:
            img_bytes = self.storage.read_bytes(asset["storage_key"])
        except FileNotFoundError as exc:
            raise DocumentNotFoundError("Visual asset file is missing from storage.") from exc
        return asset, img_bytes

    def delete_document(self, doc_id: str) -> dict[str, Any]:
        """Remove database records, primary file, and all extracted visual assets."""
        doc = self.get_document(doc_id)
        assets = self.repository.get_document_assets(doc_id)
        keys_to_delete = {doc["storage_key"]} | {
            asset["storage_key"] for asset in assets
        }

        deleted_from_db = self.repository.delete_document(doc_id)
        if not deleted_from_db:
            raise DocumentNotFoundError(f"Document '{doc_id}' was not found.")

        for key in keys_to_delete:
            self.storage.delete(key)

        logger.info(
            "Deleted document and %d storage file(s): document_id=%s filename=%s",
            len(keys_to_delete),
            doc_id,
            doc["filename"],
        )
        return {
            "deleted": True,
            "document_id": doc_id,
            "filename": doc["filename"],
        }

    def search_documents(
        self, query: str, mode: str = "all", visual_only: bool = False
    ) -> dict[str, Any]:
        """Execute keyword search across indexed documents and matching visual assets."""
        return self.search_service.search(
            raw_query=query, mode=mode, visual_only=visual_only
        )

    def get_statistics(self) -> dict[str, Any]:
        """Return aggregate dashboard metrics and backend metadata."""
        stats = self.repository.get_statistics()
        stats["storage_backend"] = self.storage.backend_name
        return stats

    @staticmethod
    def _public_metadata(record: dict[str, Any]) -> dict[str, Any]:
        """Return metadata summary suitable for upload responses and lists."""
        return {
            "document_id": record["document_id"],
            "filename": record["filename"],
            "storage_key": record["storage_key"],
            "file_type": record["file_type"],
            "mime_type": record["mime_type"],
            "file_size": record["file_size"],
            "page_count": record["page_count"],
            "word_count": record["word_count"],
            "char_count": record["char_count"],
            "storage_backend": record["storage_backend"],
            "status": record["status"],
            "upload_timestamp": record["upload_timestamp"],
        }
