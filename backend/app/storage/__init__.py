from app.core.config import get_settings
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageError

_storage: ObjectStorage | None = None


def get_storage() -> ObjectStorage:
    global _storage
    if _storage is None:
        s = get_settings()
        if s.storage_backend == "s3":
            from app.storage.s3 import S3Storage

            _storage = S3Storage(
                s.s3_bucket,
                endpoint_url=s.s3_endpoint_url,
                region=s.s3_region,
                access_key=s.s3_access_key.get_secret_value() if s.s3_access_key else None,
                secret_key=s.s3_secret_key.get_secret_value() if s.s3_secret_key else None,
            )
        else:
            from app.storage.local import LocalStorage

            _storage = LocalStorage(s.storage_local_path)
    return _storage


def set_storage(storage: ObjectStorage | None) -> None:
    """For tests."""
    global _storage
    _storage = storage


__all__ = ["ObjectNotFoundError", "ObjectStorage", "StorageError", "get_storage", "set_storage"]
