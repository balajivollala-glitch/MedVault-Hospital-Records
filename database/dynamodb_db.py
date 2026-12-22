"""Amazon DynamoDB repository implementation (ready for future AWS integration).

Credentials are NEVER hardcoded here. Boto3 automatically resolves credentials
from an EC2 IAM Instance Profile, environment variables, or AWS CLI configuration.
"""

from __future__ import annotations

from typing import Any

from database.base import DocumentRepository


class DynamoDBDocumentRepository(DocumentRepository):
    """DynamoDB-backed DocumentRepository for AWS deployment."""

    def __init__(self, table_name: str, region_name: str) -> None:
        if not table_name:
            raise ValueError("DYNAMODB_TABLE_NAME must be set when using DynamoDB.")

        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError(
                "boto3 is required for DynamoDBDocumentRepository."
            ) from exc

        self.table_name = table_name
        self.region_name = region_name
        self._dynamodb = boto3.resource("dynamodb", region_name=region_name)
        self._table = self._dynamodb.Table(table_name)

    def init_db(self) -> None:
        """Verify DynamoDB table accessibility (table provisioning happens in AWS)."""
        self._table.load()

    def save_document(self, document_data: dict[str, Any]) -> dict[str, Any]:
        """Store document item in DynamoDB."""
        self._table.put_item(Item=document_data)
        return dict(document_data)

    def save_document_pages(
        self, document_id: str, pages: list[dict[str, Any]]
    ) -> None:
        """Persist page-level extracted text on the DynamoDB document record."""
        if not pages:
            return
        self._table.update_item(
            Key={"document_id": document_id},
            UpdateExpression="SET pages = :p",
            ExpressionAttributeValues={":p": pages},
        )

    def save_document_assets(
        self, document_id: str, assets: list[dict[str, Any]]
    ) -> None:
        """Persist visual asset metadata on the DynamoDB document record."""
        if not assets:
            return
        self._table.update_item(
            Key={"document_id": document_id},
            UpdateExpression="SET assets = :a",
            ExpressionAttributeValues={":a": assets},
        )

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        """Fetch a document item by partition key 'document_id'."""
        response = self._table.get_item(Key={"document_id": doc_id})
        item = response.get("Item")
        return dict(item) if item else None

    def get_document_pages(self, doc_id: str) -> list[dict[str, Any]]:
        """Return page-level records stored on the DynamoDB item."""
        item = self.get_document(doc_id)
        return list(item.get("pages", [])) if item else []

    def get_document_assets(self, doc_id: str) -> list[dict[str, Any]]:
        """Return asset metadata stored on the DynamoDB item."""
        item = self.get_document(doc_id)
        return list(item.get("assets", [])) if item else []

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        """Locate an asset record across DynamoDB items."""
        for item in self.list_documents(limit=500, offset=0):
            for asset in item.get("assets", []):
                if asset.get("asset_id") == asset_id:
                    return dict(asset)
        return None

    def list_documents(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        """Scan documents and sort by upload_timestamp descending."""
        response = self._table.scan(Limit=limit + offset)
        items = sorted(
            response.get("Items", []),
            key=lambda item: item.get("upload_timestamp", ""),
            reverse=True,
        )
        return [dict(item) for item in items[offset : offset + limit]]

    def search_documents(
        self, keywords: list[str], mode: str = "all"
    ) -> list[dict[str, Any]]:
        """Perform keyword filtering across stored DynamoDB items."""
        cleaned = [kw.strip().lower() for kw in keywords if kw.strip()]
        if not cleaned:
            return []

        items = self.list_documents(limit=500, offset=0)
        matches: list[dict[str, Any]] = []
        for item in items:
            haystack = (
                f"{item.get('filename', '')} {item.get('extracted_text', '')}"
            ).lower()
            if mode == "any":
                matched = any(kw in haystack for kw in cleaned)
            else:
                matched = all(kw in haystack for kw in cleaned)
            if matched:
                matches.append(item)
        return matches

    def delete_document(self, doc_id: str) -> bool:
        """Delete a document item from DynamoDB."""
        response = self._table.delete_item(
            Key={"document_id": doc_id},
            ReturnValues="ALL_OLD",
        )
        return "Attributes" in response

    def get_statistics(self) -> dict[str, Any]:
        """Compute aggregate statistics from stored DynamoDB items."""
        items = self.list_documents(limit=1000, offset=0)
        by_type: dict[str, dict[str, Any]] = {}
        total_words = 0
        total_pages = 0
        total_bytes = 0
        latest_upload_at: str | None = None

        for item in items:
            file_type = str(item.get("file_type", "unknown"))
            size = int(item.get("file_size", 0))
            words = int(item.get("word_count", 0))
            pages = int(item.get("page_count", 0))
            upload_ts = item.get("upload_timestamp")

            total_bytes += size
            total_words += words
            total_pages += pages
            if upload_ts and (latest_upload_at is None or upload_ts > latest_upload_at):
                latest_upload_at = str(upload_ts)

            bucket = by_type.setdefault(
                file_type,
                {
                    "file_type": file_type,
                    "count": 0,
                    "total_bytes": 0,
                    "total_words": 0,
                },
            )
            bucket["count"] += 1
            bucket["total_bytes"] += size
            bucket["total_words"] += words

        return {
            "total_documents": len(items),
            "total_words": total_words,
            "total_pages": total_pages,
            "total_bytes": total_bytes,
            "latest_upload_at": latest_upload_at,
            "by_extension": sorted(
                by_type.values(), key=lambda x: (-x["count"], x["file_type"])
            ),
        }
