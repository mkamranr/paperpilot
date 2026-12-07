from pathlib import Path

import pytest
from moto import mock_aws

from app.storage import ObjectNotFoundError, StorageError
from app.storage.local import LocalStorage
from app.storage.s3 import S3Storage


async def _roundtrip(storage, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    src = tmp_path / "src.bin"
    src.write_bytes(b"hello " * 100_000)
    key = "documents/u1/d1/original"
    await storage.put_file(key, src, "application/octet-stream")
    assert await storage.size(key) == 600_000
    assert await storage.get_bytes(key) == src.read_bytes()
    streamed = b"".join([c async for c in storage.stream(key, chunk_size=65536)])
    assert streamed == src.read_bytes()
    await storage.delete(key)
    await storage.delete(key)  # idempotent
    with pytest.raises(ObjectNotFoundError):
        await storage.get_bytes(key)
    assert await storage.health()


async def test_local_storage_roundtrip(tmp_path: Path) -> None:
    await _roundtrip(LocalStorage(tmp_path / "store"), tmp_path)


@pytest.mark.parametrize("key", ["../escape", "/etc/passwd", "a/../../b", "doc/<x>", ""])
async def test_local_storage_rejects_unsafe_keys(tmp_path: Path, key: str) -> None:
    storage = LocalStorage(tmp_path / "store")
    with pytest.raises(StorageError):
        await storage.get_bytes(key)


async def test_s3_storage_roundtrip(tmp_path: Path) -> None:
    with mock_aws():
        storage = S3Storage(
            "paperpilot-test",
            endpoint_url=None,
            region="us-east-1",
            access_key="test",
            secret_key="test",
        )
        assert not await storage.health()
        await storage.ensure_bucket()
        await _roundtrip(storage, tmp_path)
