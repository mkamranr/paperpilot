"""Operational commands.

    python -m app.cli create-admin --email admin@example.com [--name "Admin"]

The password is read from the PAPERPILOT_ADMIN_PASSWORD environment variable or prompted for,
never passed on the command line (where it would land in shell history).
"""

import argparse
import asyncio
import getpass
import os
import sys

from app.core.errors import AppError
from app.db.session import dispose_engine, get_sessionmaker
from app.models.user import UserRole
from app.repositories.users import UserRepository
from app.schemas.auth import RegisterRequest
from app.services.audit_service import AuditAction, AuditService
from app.services.auth_service import AuthService, ClientInfo


async def create_admin(email: str, name: str, password: str) -> int:
    try:
        data = RegisterRequest(email=email, password=password, full_name=name)
    except ValueError as exc:
        print(f"Invalid input: {exc}", file=sys.stderr)
        return 2
    async with get_sessionmaker()() as session:
        existing = await UserRepository(session).get_by_email(data.email)
        if existing is not None:
            existing.role = UserRole.ADMIN
            existing.email_verified = True
            user = existing
            print(f"Promoted existing user {data.email} to admin.")
        else:
            try:
                user = await AuthService(session).register(
                    email=data.email,
                    password=data.password,
                    full_name=data.full_name,
                    preferred_language="en",
                    client=ClientInfo(ip_address="cli"),
                    role=UserRole.ADMIN,
                )
            except AppError as exc:
                print(exc.message, file=sys.stderr)
                return 1
            user.email_verified = True
            print(f"Created admin {data.email}.")
        await AuditService(session).record(
            AuditAction.ADMIN_CREATED, actor_id=None, resource_type="user", resource_id=user.id
        )
        await session.commit()
    await dispose_engine()
    return 0


def _qdrant() -> tuple[str, dict, str]:
    from app.core.config import get_settings

    s = get_settings()
    key = s.qdrant_api_key.get_secret_value() if s.qdrant_api_key else ""
    return s.qdrant_url.rstrip("/"), ({"api-key": key} if key else {}), s.qdrant_collection


def qdrant_snapshot() -> int:
    """Consistent snapshot of the vector collection, written to stdout (used by backup.sh)."""
    import httpx

    url, headers, coll = _qdrant()
    with httpx.Client(headers=headers, timeout=600) as c:
        r = c.post(f"{url}/collections/{coll}/snapshots", params={"wait": "true"})
        if r.status_code == 404:
            print(f"collection {coll} does not exist yet; nothing to back up", file=sys.stderr)
            return 3
        r.raise_for_status()
        name = r.json()["result"]["name"]
        with c.stream("GET", f"{url}/collections/{coll}/snapshots/{name}") as dl:
            dl.raise_for_status()
            for chunk in dl.iter_bytes(1024 * 1024):
                sys.stdout.buffer.write(chunk)
        c.delete(f"{url}/collections/{coll}/snapshots/{name}")  # don't fill the volume
    return 0


def qdrant_restore() -> int:
    """Replaces the vector collection with a snapshot read from stdin (used by restore.sh)."""
    import httpx

    url, headers, coll = _qdrant()
    data = sys.stdin.buffer.read()
    with httpx.Client(headers=headers, timeout=1800) as c:
        r = c.post(
            f"{url}/collections/{coll}/snapshots/upload",
            params={"priority": "snapshot", "wait": "true"},
            files={"snapshot": ("collection.snapshot", data)},
        )
        r.raise_for_status()
    print(f"restored {coll} ({len(data) // 1024} KiB)", file=sys.stderr)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="paperpilot")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="Create or promote an administrator")
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="Administrator")
    sub.add_parser("qdrant-snapshot", help="Write a vector-collection snapshot to stdout")
    sub.add_parser("qdrant-restore", help="Restore the vector collection from stdin")
    sub.add_parser("retention-sweep", help="Run one retention pass now")
    args = parser.parse_args()

    if args.command == "create-admin":
        password = os.environ.get("PAPERPILOT_ADMIN_PASSWORD") or getpass.getpass("Password: ")
        sys.exit(asyncio.run(create_admin(args.email, args.name, password)))
    elif args.command == "qdrant-snapshot":
        sys.exit(qdrant_snapshot())
    elif args.command == "qdrant-restore":
        sys.exit(qdrant_restore())
    elif args.command == "retention-sweep":
        from app.workers.pipeline import retention_sweep

        print(asyncio.run(retention_sweep()))


if __name__ == "__main__":
    main()
