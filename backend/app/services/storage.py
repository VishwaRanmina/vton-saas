from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import quote

from app.core.config import settings


class StorageService(Protocol):
    def upload_result(
        self, data: bytes, content_type: str, store_id: uuid.UUID, log_id: uuid.UUID
    ) -> str: ...

    def get_signed_url(self, object_key: str, expires_seconds: int) -> str: ...

    def delete_object(self, object_key: str) -> None: ...

    def purge_expired(self, cutoff_epoch_or_dt: float | datetime) -> int: ...

    def object_exists(self, object_key: str) -> bool: ...

    def read_object(self, object_key: str) -> bytes: ...


def _safe_key(object_key: str) -> PurePosixPath:
    key = PurePosixPath(object_key)
    if key.is_absolute() or not key.parts or any(part in {"", ".", ".."} for part in key.parts):
        raise ValueError("Invalid storage object key.")
    return key


class LocalStorageService:
    def __init__(self, results_dir: str | Path | None = None) -> None:
        if settings.ENVIRONMENT == "production":
            raise RuntimeError("Local result storage is restricted to development and tests.")
        self.root = Path(results_dir or settings.RESULTS_DIR).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, object_key: str) -> Path:
        candidate = (self.root / Path(*_safe_key(object_key).parts)).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError("Invalid storage object key.")
        return candidate

    def upload_result(
        self, data: bytes, content_type: str, store_id: uuid.UUID, log_id: uuid.UUID
    ) -> str:
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(
            content_type.lower(), ".png"
        )
        key = f"stores/{store_id}/{log_id}{ext}"
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def get_signed_url(self, object_key: str, expires_seconds: int) -> str:
        key = str(_safe_key(object_key))
        expiry = int(time.time()) + min(
            max(1, expires_seconds), settings.AUTO_DELETE_MINUTES * 60
        )
        message = f"{key}:{expiry}".encode()
        signature = hmac.new(
            settings.STORAGE_URL_SIGNING_KEY.encode(), message, hashlib.sha256
        ).hexdigest()
        return (
            f"{settings.PUBLIC_BASE_URL.rstrip('/')}/results/{quote(key, safe='/')}"
            f"?expires={expiry}&signature={signature}"
        )

    def verify_signed_request(self, object_key: str, expires: int, signature: str) -> bool:
        if expires < int(time.time()):
            return False
        expected = hmac.new(
            settings.STORAGE_URL_SIGNING_KEY.encode(),
            f"{object_key}:{expires}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    def read_object(self, object_key: str) -> bytes:
        return self._path(object_key).read_bytes()

    def object_exists(self, object_key: str) -> bool:
        try:
            path = self._path(object_key)
            return path.is_file() and not path.is_symlink()
        except (OSError, ValueError):
            return False

    def delete_object(self, object_key: str) -> None:
        try:
            self._path(object_key).unlink()
        except FileNotFoundError:
            pass

    def purge_expired(self, cutoff_epoch_or_dt: float | datetime) -> int:
        cutoff = (
            cutoff_epoch_or_dt.timestamp()
            if isinstance(cutoff_epoch_or_dt, datetime)
            else float(cutoff_epoch_or_dt)
        )
        deleted = 0
        for path in self.root.rglob("*"):
            try:
                if (
                    path.is_file()
                    and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                    and not path.is_symlink()
                    and path.stat().st_mtime <= cutoff
                ):
                    path.unlink()
                    deleted += 1
            except OSError:
                continue
        return deleted


class S3StorageService:
    def __init__(self) -> None:
        if not (settings.S3_BUCKET and settings.S3_ACCESS_KEY_ID and settings.S3_SECRET_ACCESS_KEY):
            raise RuntimeError("S3 storage requires bucket and access credentials.")
        try:
            import boto3
        except ImportError as exc:  # pragma: no cover - requires deployment extra
            raise RuntimeError("Install boto3 to use S3-compatible storage.") from exc
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL or None,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID,
            aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
        )
        self.bucket = settings.S3_BUCKET

    def upload_result(
        self, data: bytes, content_type: str, store_id: uuid.UUID, log_id: uuid.UUID
    ) -> str:
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(
            content_type.lower(), ".png"
        )
        key = f"stores/{store_id}/{log_id}{ext}"
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )
        return key

    def get_signed_url(self, object_key: str, expires_seconds: int) -> str:
        _safe_key(object_key)
        return str(
            self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": object_key},
                ExpiresIn=min(max(1, expires_seconds), settings.AUTO_DELETE_MINUTES * 60),
            )
        )

    def delete_object(self, object_key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=str(_safe_key(object_key)))

    def object_exists(self, object_key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=str(_safe_key(object_key)))
            return True
        except Exception as exc:  # boto3 client errors are provider-specific types
            response = getattr(exc, "response", {})
            code = str(response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
            if code == "404":
                return False
            raise

    def read_object(self, object_key: str) -> bytes:
        result = self.client.get_object(Bucket=self.bucket, Key=str(_safe_key(object_key)))
        return result["Body"].read()

    def purge_expired(self, cutoff_epoch_or_dt: float | datetime) -> int:
        cutoff = (
            cutoff_epoch_or_dt
            if isinstance(cutoff_epoch_or_dt, datetime)
            else datetime.fromtimestamp(float(cutoff_epoch_or_dt), tz=UTC)
        )
        deleted = 0
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix="stores/"):
            for item in page.get("Contents", []):
                if item.get("LastModified") and item["LastModified"] <= cutoff:
                    self.delete_object(str(item["Key"]))
                    deleted += 1
        return deleted


_storage: StorageService | None = None


def get_storage_service() -> StorageService:
    global _storage
    if _storage is None:
        _storage = S3StorageService() if settings.STORAGE_BACKEND == "s3" else LocalStorageService()
    return _storage


def reset_storage_service() -> None:
    global _storage
    _storage = None
