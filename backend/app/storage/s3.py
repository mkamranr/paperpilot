import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.storage.base import ObjectNotFoundError, StorageError


class S3Storage:
    """S3-compatible storage. boto3 is synchronous, so calls run in a thread."""

    name = "s3"

    def __init__(
        self,
        bucket: str,
        *,
        endpoint_url: str | None,
        region: str,
        access_key: str | None,
        secret_key: str | None,
    ) -> None:
        self.bucket = bucket
        self.client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version="s3v4",
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
                s3={"addressing_style": "path"},  # required by most self-hosted stores
            ),
        )

    async def _call(self, fn: str, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(getattr(self.client, fn), **kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise ObjectNotFoundError(kwargs.get("Key", "")) from exc
            raise StorageError(f"S3 {fn} failed: {code}") from exc
        except BotoCoreError as exc:
            raise StorageError(f"S3 {fn} failed") from exc

    async def ensure_bucket(self) -> None:
        try:
            await self._call("head_bucket", Bucket=self.bucket)
        except StorageError:
            await self._call("create_bucket", Bucket=self.bucket)

    async def put_file(self, key: str, source: Path, content_type: str) -> None:
        try:
            await asyncio.to_thread(
                self.client.upload_file,
                str(source),
                self.bucket,
                key,
                ExtraArgs={"ContentType": content_type},
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("S3 upload failed") from exc

    async def get_bytes(self, key: str) -> bytes:
        obj = await self._call("get_object", Bucket=self.bucket, Key=key)
        return await asyncio.to_thread(obj["Body"].read)

    async def stream(self, key: str, chunk_size: int = 1024 * 256) -> AsyncIterator[bytes]:
        obj = await self._call("get_object", Bucket=self.bucket, Key=key)
        body = obj["Body"]
        try:
            while chunk := await asyncio.to_thread(body.read, chunk_size):
                yield chunk
        finally:
            body.close()

    async def size(self, key: str) -> int:
        head = await self._call("head_object", Bucket=self.bucket, Key=key)
        return int(head["ContentLength"])

    async def delete(self, key: str) -> None:
        await self._call("delete_object", Bucket=self.bucket, Key=key)

    async def health(self) -> bool:
        try:
            await self._call("head_bucket", Bucket=self.bucket)
            return True
        except StorageError:
            return False
