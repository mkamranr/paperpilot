"""Malware scanning hook for uploads (spec §11.2).

MALWARE_SCANNER=clamav streams each upload to clamd (INSTREAM protocol, TCP) before it is
stored. Infected files are rejected and audited. If the scanner can't be reached the upload is
refused (MALWARE_SCAN_FAIL_CLOSED=true, default) or accepted with a warning log (false)."""

import asyncio
import struct
from pathlib import Path
from typing import Protocol

from prometheus_client import Counter

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)
SCANS = Counter("paperpilot_malware_scans_total", "Upload scans", ["result"])
CHUNK = 64 * 1024


class ScanError(Exception):
    pass


class Scanner(Protocol):
    name: str

    async def scan(self, path: Path) -> str | None:
        """Signature name if infected, None if clean. Raises ScanError if it can't tell."""

    async def health(self) -> bool: ...


class NoScanner:
    name = "none"

    async def scan(self, path: Path) -> str | None:
        return None

    async def health(self) -> bool:
        return True


class ClamAVScanner:
    name = "clamav"

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port, self.timeout = host, port, timeout

    async def _command(self, payload: Path | None, command: bytes) -> bytes:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), self.timeout
        )
        try:
            writer.write(command)
            if payload is not None:
                with payload.open("rb") as fh:
                    while chunk := fh.read(CHUNK):
                        writer.write(struct.pack("!L", len(chunk)) + chunk)
                        await writer.drain()
                writer.write(struct.pack("!L", 0))
            await writer.drain()
            return await asyncio.wait_for(reader.read(4096), self.timeout)
        finally:
            writer.close()

    async def scan(self, path: Path) -> str | None:
        try:
            reply = (
                (await self._command(path, b"zINSTREAM\0")).rstrip(b"\0").decode(errors="replace")
            )
        except (OSError, TimeoutError) as exc:
            raise ScanError(str(exc)) from exc
        # "stream: OK" | "stream: <signature> FOUND" | "INSTREAM size limit exceeded. ERROR"
        if reply.endswith("FOUND"):
            return reply.removeprefix("stream:").removesuffix("FOUND").strip() or "unknown"
        if reply.endswith("OK"):
            return None
        raise ScanError(reply[:200])

    async def health(self) -> bool:
        try:
            return (await self._command(None, b"zPING\0")).startswith(b"PONG")
        except (OSError, TimeoutError):
            return False


_override: Scanner | None = None


def get_scanner() -> Scanner:
    if _override is not None:
        return _override
    s = get_settings()
    if s.malware_scanner == "clamav":
        return ClamAVScanner(s.clamav_host, s.clamav_port, s.clamav_timeout_seconds)
    return NoScanner()


def set_scanner(scanner: Scanner | None) -> None:
    global _override
    _override = scanner
