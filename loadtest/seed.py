"""Creates load-test accounts directly in the database (bypasses the sign-up rate limit).

    docker compose exec -T backend python /app/loadtest/seed.py 25     # or locally:
    cd backend && PYTHONPATH=. python ../loadtest/seed.py 25

Accounts: loadtest+<n>@example.com / password from LOADTEST_PASSWORD (default below).
Delete them afterwards from Administration or with --delete."""

import asyncio
import os
import sys

from sqlalchemy import delete, select

from app.core.security import hash_password
from app.db.session import dispose_engine, get_sessionmaker
from app.models.user import User

PASSWORD = os.environ.get("LOADTEST_PASSWORD", "loadtest-password-123")


async def main(n: int, remove: bool) -> None:
    async with get_sessionmaker()() as s:
        if remove:
            await s.execute(delete(User).where(User.email.like("loadtest+%@example.com")))
        else:
            existing = set((await s.execute(
                select(User.email).where(User.email.like("loadtest+%@example.com"))
            )).scalars())
            for i in range(n):
                email = f"loadtest+{i}@example.com"
                if email not in existing:
                    s.add(User(email=email, full_name=f"Load test {i}",
                               password_hash=hash_password(PASSWORD), email_verified=True))
        await s.commit()
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 25,
                     "--delete" in sys.argv))
