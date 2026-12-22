"""Storage service abstraction for local filesystem and Amazon S3."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class StorageService(ABC):
    """Abstract file storage contract for local and cloud backends."""

    backend_name: str

    @abstractmethod
    def save_bytes(
        self, content: bytes, stored_filename: str, content_type: str = ""
    ) -> str:
        """Persist raw file bytes and return the backend storage key."""

    @abstractmethod
    def read_bytes(self, storage_key: str) -> bytes:
        """Read and return raw bytes for a previously stored file."""

    @abstractmethod
    def delete(self, storage_key: str) -> bool:
        """Delete a stored file. Returns True if deleted or False if missing."""

    @abstractmethod
    def exists(self, storage_key: str) -> bool:
        """Return True if the stored file exists."""


class LocalStorageService(StorageService):
    """Stores uploaded documents in a local directory (development / single-EC2)."""

    backend_name = "local"

    def __init__(self, upload_folder: str) -> None:
        self.upload_dir = Path(upload_folder).resolve()
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, filename_or_key: str) -> Path:
        raw = (filename_or_key or "").strip()
        if not raw or raw in {".", ".."} or "/" in raw or "\\" in raw:
            raise ValueError("Invalid storage key: path traversal or separator detected.")

        candidate = (self.upload_dir / raw).resolve()
        if candidate.parent != self.upload_dir:
            raise ValueError("Invalid storage path outside upload directory.")
        return candidate

    def save_bytes(
        self, content: bytes, stored_filename: str, content_type: str = ""
    ) -> str:
        """Write file bytes to the local uploads directory."""
        destination = self._safe_path(stored_filename)
        destination.write_bytes(content)
        logger.info(
            "Stored file locally: storage_key=%s bytes=%d",
            destination.name,
            len(content),
        )
        return destination.name

    def read_bytes(self, storage_key: str) -> bytes:
        """Read file bytes from the local uploads directory."""
        target = self._safe_path(storage_key)
        if not target.is_file():
            raise FileNotFoundError(f"Stored file not found: {storage_key}")
        return target.read_bytes()

    def delete(self, storage_key: str) -> bool:
        """Remove file from local uploads directory if it exists."""
        target = self._safe_path(storage_key)
        if target.is_file():
            target.unlink()
            logger.info("Deleted local file: storage_key=%s", storage_key)
            return True
        return False

    def exists(self, storage_key: str) -> bool:
        """Check whether the file exists in local storage."""
        try:
            return self._safe_path(storage_key).is_file()
        except ValueError:
            return False


class S3StorageService(StorageService):
    """Amazon S3 storage implementation (ready for future AWS integration).

    Credentials are never hardcoded; boto3 resolves credentials from an EC2
    IAM role, environment variables, or AWS CLI profile.
    """

    backend_name = "s3"

    def __init__(
        self,
        bucket_name: str,
        region_name: str,
        key_prefix: str = "documents/",
    ) -> None:
        if not bucket_name:
            raise ValueError("S3_BUCKET_NAME must be set when STORAGE_BACKEND=s3.")

        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError("boto3 is required for S3StorageService.") from exc

        self.bucket_name = bucket_name
        self.region_name = region_name
        self.key_prefix = key_prefix.strip("/")
        self._client = boto3.client("s3", region_name=region_name)

    def _build_key(self, stored_filename: str) -> str:
        clean_name = Path(stored_filename).name
        return f"{self.key_prefix}/{clean_name}" if self.key_prefix else clean_name

    def save_bytes(
        self, content: bytes, stored_filename: str, content_type: str = ""
    ) -> str:
        """Upload file bytes to the configured S3 bucket."""
        key = (
            stored_filename
            if stored_filename.startswith(f"{self.key_prefix}/")
            else self._build_key(stored_filename)
        )
        extra_args: dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": key,
            "Body": content,
        }
        if content_type:
            extra_args["ContentType"] = content_type
        self._client.put_object(**extra_args)
        logger.info("Uploaded file to S3: bucket=%s key=%s", self.bucket_name, key)
        return key

    def read_bytes(self, storage_key: str) -> bytes:
        """Download file bytes from S3."""
        response = self._client.get_object(Bucket=self.bucket_name, Key=storage_key)
        return bytes(response["Body"].read())

    def delete(self, storage_key: str) -> bool:
        """Delete object from S3."""
        self._client.delete_object(Bucket=self.bucket_name, Key=storage_key)
        logger.info("Deleted file from S3: bucket=%s key=%s", self.bucket_name, storage_key)
        return True

    def exists(self, storage_key: str) -> bool:
        """Check whether object exists in S3."""
        try:
            self._client.head_object(Bucket=self.bucket_name, Key=storage_key)
            return True
        except Exception:
            return False


def get_storage_service(config: Mapping[str, Any]) -> StorageService:
    """Instantiate the configured StorageService (local or s3)."""
    backend = str(config.get("STORAGE_BACKEND", "local")).strip().lower()

    if backend == "local":
        return LocalStorageService(upload_folder=str(config["UPLOAD_FOLDER"]))
    if backend == "s3":
        return S3StorageService(
            bucket_name=str(config.get("S3_BUCKET_NAME", "")),
            region_name=str(config.get("AWS_REGION", "us-east-1")),
            key_prefix=str(config.get("S3_KEY_PREFIX", "documents/")),
        )

    raise ValueError(
        f"Unsupported STORAGE_BACKEND '{backend}'. Expected 'local' or 's3'."
    )
