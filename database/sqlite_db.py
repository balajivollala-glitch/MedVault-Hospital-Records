"""SQLite implementation of the DocumentRepository interface."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from database.base import DocumentRepository

logger = logging.getLogger(__name__)


class SQLiteDocumentRepository(DocumentRepository):
    """Stores document metadata, page index, and visual asset references in SQLite."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db_file = Path(self.db_path)
        db_file.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_file))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create required tables and indexes if they do not already exist."""
        with self._connection() as conn:
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(documents)").fetchall()
            }
            if existing_cols and "document_id" not in existing_cols:
                row_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                if row_count == 0:
                    logger.info("Replacing legacy empty documents table with updated schema.")
                    conn.execute("DROP TABLE documents")
                else:
                    logger.info("Migrating legacy documents table to new column names.")
                    conn.execute("ALTER TABLE documents RENAME TO documents_legacy")
                    self._create_schema(conn)
                    conn.execute(
                        """
                        INSERT INTO documents (
                            document_id, filename, storage_key, file_type, mime_type,
                            file_size, page_count, word_count, char_count, extracted_text,
                            storage_backend, status, upload_timestamp
                        )
                        SELECT
                            id, original_filename, storage_path, file_extension, mime_type,
                            file_size, page_count, word_count, char_count, extracted_text,
                            storage_backend, status, created_at
                        FROM documents_legacy
                        """
                    )
                    conn.execute("DROP TABLE documents_legacy")
                    return

            self._create_schema(conn)
        logger.info("SQLite database initialized at %s", self.db_path)

    @staticmethod
    def _create_schema(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                storage_key TEXT NOT NULL,
                file_type TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                file_size INTEGER NOT NULL DEFAULT 0,
                page_count INTEGER NOT NULL DEFAULT 0,
                word_count INTEGER NOT NULL DEFAULT 0,
                char_count INTEGER NOT NULL DEFAULT 0,
                extracted_text TEXT NOT NULL DEFAULT '',
                storage_backend TEXT NOT NULL DEFAULT 'local',
                status TEXT NOT NULL DEFAULT 'indexed',
                upload_timestamp TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                page_number INTEGER NOT NULL,
                page_text TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (document_id) REFERENCES documents (document_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS document_assets (
                asset_id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                page_number INTEGER NOT NULL DEFAULT 1,
                asset_type TEXT NOT NULL,
                storage_key TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                caption TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (document_id) REFERENCES documents (document_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_uploaded_at ON documents (upload_timestamp DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_file_type ON documents (file_type)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pages_doc ON document_pages (document_id, page_number)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_assets_doc ON document_assets (document_id, page_number)"
        )

    def save_document(self, document_data: dict[str, Any]) -> dict[str, Any]:
        """Insert a document record into SQLite and return it."""
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    document_id,
                    filename,
                    storage_key,
                    file_type,
                    mime_type,
                    file_size,
                    page_count,
                    word_count,
                    char_count,
                    extracted_text,
                    storage_backend,
                    status,
                    upload_timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document_data["document_id"],
                    document_data["filename"],
                    document_data["storage_key"],
                    document_data["file_type"],
                    document_data["mime_type"],
                    int(document_data.get("file_size", 0)),
                    int(document_data.get("page_count", 0)),
                    int(document_data.get("word_count", 0)),
                    int(document_data.get("char_count", 0)),
                    document_data.get("extracted_text", ""),
                    document_data.get("storage_backend", "local"),
                    document_data.get("status", "indexed"),
                    document_data["upload_timestamp"],
                ),
            )
        logger.info(
            "Saved document metadata in SQLite: document_id=%s filename=%s",
            document_data["document_id"],
            document_data["filename"],
        )
        return dict(document_data)

    def save_document_pages(
        self, document_id: str, pages: list[dict[str, Any]]
    ) -> None:
        """Persist page-level text entries for a document."""
        if not pages:
            return
        with self._connection() as conn:
            conn.executemany(
                """
                INSERT INTO document_pages (document_id, page_number, page_text)
                VALUES (?, ?, ?)
                """,
                [
                    (document_id, int(page["page_number"]), page.get("page_text", ""))
                    for page in pages
                ],
            )

    def save_document_assets(
        self, document_id: str, assets: list[dict[str, Any]]
    ) -> None:
        """Persist visual asset metadata rows (page previews, embedded/reference images)."""
        if not assets:
            return
        with self._connection() as conn:
            conn.executemany(
                """
                INSERT INTO document_assets (
                    asset_id, document_id, page_number, asset_type,
                    storage_key, mime_type, width, height, caption
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        asset["asset_id"],
                        document_id,
                        int(asset.get("page_number", 1)),
                        asset["asset_type"],
                        asset["storage_key"],
                        asset["mime_type"],
                        int(asset.get("width", 0)),
                        int(asset.get("height", 0)),
                        asset.get("caption", ""),
                    )
                    for asset in assets
                ],
            )

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        """Return a single document dictionary by document_id or None."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE document_id = ?", (doc_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def get_document_pages(self, doc_id: str) -> list[dict[str, Any]]:
        """Return page-level records for a document ordered by page_number."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT page_number, page_text
                FROM document_pages
                WHERE document_id = ?
                ORDER BY page_number ASC
                """,
                (doc_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_document_assets(self, doc_id: str) -> list[dict[str, Any]]:
        """Return visual asset metadata associated with a document."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT asset_id, document_id, page_number, asset_type,
                       storage_key, mime_type, width, height, caption
                FROM document_assets
                WHERE document_id = ?
                ORDER BY page_number ASC, asset_type ASC
                """,
                (doc_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        """Return a single asset metadata dictionary by asset_id."""
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT asset_id, document_id, page_number, asset_type,
                       storage_key, mime_type, width, height, caption
                FROM document_assets
                WHERE asset_id = ?
                """,
                (asset_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_documents(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """List documents ordered by newest upload timestamp."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    d.document_id,
                    d.filename,
                    d.storage_key,
                    d.file_type,
                    d.mime_type,
                    d.file_size,
                    d.page_count,
                    d.word_count,
                    d.char_count,
                    d.storage_backend,
                    d.status,
                    d.upload_timestamp,
                    (SELECT COUNT(*) FROM document_assets a WHERE a.document_id = d.document_id) AS asset_count
                FROM documents d
                ORDER BY d.upload_timestamp DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_documents(
        self, keywords: list[str], mode: str = "all"
    ) -> list[dict[str, Any]]:
        """Find documents matching keywords in filename or extracted text."""
        cleaned = [kw.strip().lower() for kw in keywords if kw.strip()]
        if not cleaned:
            return []

        joiner = " OR " if mode == "any" else " AND "
        clauses: list[str] = []
        params: list[str] = []
        for kw in cleaned:
            escaped = kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            clauses.append(
                "(LOWER(filename) LIKE ? ESCAPE '\\' OR LOWER(extracted_text) LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern])

        where_sql = joiner.join(clauses)
        query = f"""
            SELECT *
            FROM documents
            WHERE {where_sql}
            ORDER BY upload_timestamp DESC
        """
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def delete_document(self, doc_id: str) -> bool:
        """Delete a document record and its dependent page/asset records."""
        with self._connection() as conn:
            conn.execute("DELETE FROM document_assets WHERE document_id = ?", (doc_id,))
            conn.execute("DELETE FROM document_pages WHERE document_id = ?", (doc_id,))
            cursor = conn.execute(
                "DELETE FROM documents WHERE document_id = ?", (doc_id,)
            )
            deleted = cursor.rowcount > 0
        if deleted:
            logger.info("Deleted document record from SQLite: document_id=%s", doc_id)
        return deleted

    def get_statistics(self) -> dict[str, Any]:
        """Compute aggregate statistics from documents and visual assets tables."""
        with self._connection() as conn:
            totals_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_documents,
                    COALESCE(SUM(word_count), 0) AS total_words,
                    COALESCE(SUM(page_count), 0) AS total_pages,
                    COALESCE(SUM(file_size), 0) AS total_bytes,
                    MAX(upload_timestamp) AS latest_upload_at
                FROM documents
                """
            ).fetchone()

            assets_row = conn.execute(
                """
                SELECT COUNT(*) AS total_visual_assets
                FROM document_assets
                """
            ).fetchone()

            breakdown_rows = conn.execute(
                """
                SELECT
                    file_type,
                    COUNT(*) AS count,
                    COALESCE(SUM(file_size), 0) AS total_bytes,
                    COALESCE(SUM(word_count), 0) AS total_words
                FROM documents
                GROUP BY file_type
                ORDER BY count DESC, file_type ASC
                """
            ).fetchall()

        return {
            "total_documents": int(totals_row["total_documents"]),
            "total_words": int(totals_row["total_words"]),
            "total_pages": int(totals_row["total_pages"]),
            "total_bytes": int(totals_row["total_bytes"]),
            "total_visual_assets": int(assets_row["total_visual_assets"]),
            "latest_upload_at": totals_row["latest_upload_at"],
            "by_extension": [dict(row) for row in breakdown_rows],
        }
