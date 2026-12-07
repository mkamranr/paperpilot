import asyncio
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from app.storage.base import ObjectNotFoundError, StorageError

_ALLOWED = set("abcdefghijklmnopqrstuvwxyz0123456789-_/.")


class LocalStorage:
    name = "local"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        # Keys are internal, but validate anyway so a bug can never escape the root.
        if not key or key.startswith("/") or ".." in key or not set(key.lower()) <= _ALLOWED:
            raise StorageError("Invalid storage key")
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise StorageError("Invalid storage key")
        return path

    async def put_file(self, key: str, source: Path, content_type: str) -> None:
        dest = self._path(key)

        def _copy() -> None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".partial")
            shutil.copyfile(source, tmp)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)  # atomic: readers never see half a file

        try:
            await asyncio.to_thread(_copy)
        except OSError as exc:
            raise StorageError("Could not write file") from exc

    async def get_bytes(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(key) from exc
        except OSError as exc:
            raise StorageError("Could not read file") from exc

    async def stream(self, key: str, chunk_size: int = 1024 * 256) -> AsyncIterator[bytes]:
        path = self._path(key)
        try:
            f = await asyncio.to_thread(open, path, "rb")
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(key) from exc
        try:
            while chunk := await asyncio.to_thread(f.read, chunk_size):
                yield chunk
        finally:
            f.close()

    async def size(self, key: str) -> int:
        try:
            return (await asyncio.to_thread(self._path(key).stat)).st_size
        except FileNotFoundError as exc:
            raise ObjectNotFoundError(key) from exc

    async def delete(self, key: str) -> None:
        path = self._path(key)

        def _rm() -> None:
            path.unlink(missing_ok=True)
            # Remove now-empty parent folders up to the root.
            parent = path.parent
            while parent != self.root and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent

        try:
            await asyncio.to_thread(_rm)
        except OSError as exc:
            raise StorageError("Could not delete file") from exc

    async def health(self) -> bool:
        def _check() -> bool:
            self.root.mkdir(parents=True, exist_ok=True)
            return os.access(self.root, os.W_OK)

        try:
            return await asyncio.to_thread(_check)
        except OSError:
            return False
