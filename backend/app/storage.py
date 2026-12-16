"""Object/file storage abstraction supporting local disk (dev) and S3-compatible buckets (prod)."""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from app.config import get_settings


class StorageBackend(ABC):
    """Abstract binary object store keyed by tenant-scoped safe object keys."""

    @abstractmethod
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        ...

    @abstractmethod
    def get_bytes(self, key: str) -> bytes:
        ...

    @abstractmethod
    def exists(self, key: str) -> bool:
        ...


class LocalStorageBackend(StorageBackend):
    """Stores objects inside LOCAL_STORAGE_PATH with strict path-traversal protection."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, key: str) -> Path:
        clean_key = key.lstrip("/")
        target = (self.root / clean_key).resolve()
        if target != self.root and self.root not in target.parents:
            raise ValueError("Unsafe storage key rejected")
        return target

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        target = self._resolve_safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def get_bytes(self, key: str) -> bytes:
        target = self._resolve_safe_path(key)
        if not target.exists():
            raise FileNotFoundError(f"Stored object missing for key={key}")
        return target.read_bytes()

    def exists(self, key: str) -> bool:
        return self._resolve_safe_path(key).exists()


class S3StorageBackend(StorageBackend):
    """S3-compatible object store (AWS S3, Cloudflare R2, MinIO, Backblaze B2)."""

    def __init__(
        self,
        bucket: str,
        region: str,
        endpoint_url: Optional[str] = None,
        access_key_id: Optional[str] = None,
        secret_access_key: Optional[str] = None,
    ) -> None:
        import boto3

        self.bucket = bucket
        kwargs = {"region_name": region}
        if endpoint_url:
            kwargs["endpoint_url"] = endpoint_url
        if access_key_id and secret_access_key:
            kwargs["aws_access_key_id"] = access_key_id
            kwargs["aws_secret_access_key"] = secret_access_key
        self.client = boto3.client("s3", **kwargs)

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key: str) -> bytes:
        resp = self.client.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False


_storage_instance: Optional[StorageBackend] = None


def get_storage() -> StorageBackend:
    """Return configured StorageBackend instance."""
    global _storage_instance
    if _storage_instance is not None:
        return _storage_instance
    settings = get_settings()
    if settings.storage_backend.lower() == "s3" and settings.s3_bucket:
        _storage_instance = S3StorageBackend(
            bucket=settings.s3_bucket,
            region=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url or None,
            access_key_id=settings.s3_access_key_id or None,
            secret_access_key=settings.s3_secret_access_key or None,
        )
    else:
        _storage_instance = LocalStorageBackend(settings.storage_root)
    return _storage_instance


def reset_storage_for_tests(backend: StorageBackend) -> None:
    global _storage_instance
    _storage_instance = backend


def build_raw_document_key(firm_id: str, workspace_id: str, document_id: str, extension: str) -> str:
    ext = extension.lower().lstrip(".")
    return f"firms/{firm_id}/workspaces/{workspace_id}/raw/{document_id}.{ext}"


def build_rendered_page_key(firm_id: str, workspace_id: str, document_id: str, page_number: int) -> str:
    return f"firms/{firm_id}/workspaces/{workspace_id}/pages/{document_id}_p{page_number}.png"
