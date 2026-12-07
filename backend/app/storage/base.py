"""Object storage interface. Keys are generated internally (never from user filenames).

Two implementations: local filesystem (default; a Docker volume shared by API and workers) and
any S3-compatible store (MinIO, SeaweedFS, Garage, AWS S3). Select with STORAGE_BACKEND.
"""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Protocol


class StorageError(Exception):
    """Storage is unavailable or the operation failed. Treated as transient by workers."""


class ObjectNotFoundError(StorageError):
    pass


class ObjectStorage(Protocol):
    name: str

    async def put_file(self, key: str, source: Path, content_type: str) -> None: ...

    async def get_bytes(self, key: str) -> bytes: ...

    def stream(self, key: str, chunk_size: int = 1024 * 256) -> AsyncIterator[bytes]: ...

    async def size(self, key: str) -> int: ...

    async def delete(self, key: str) -> None:
        """Idempotent: deleting a missing key is not an error."""
        ...

    async def health(self) -> bool: ...
