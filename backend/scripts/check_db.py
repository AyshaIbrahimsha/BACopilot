"""Check the database configured in backend/.env (BAC_DATABASE_URL) without printing any secret.

Usage (from backend/):  python scripts/check_db.py
Prints: host, database, user, server version, whether the connection is encrypted and the certificate verified,
and how many BA Copilot tables exist (0 before the first `alembic upgrade head`).
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import get_engine  # noqa: E402


async def main() -> int:
    settings = get_settings()
    url = make_url(settings.database_url)
    print(f"Database : {url.drivername}://{url.username}@{url.host}:{url.port}/{url.database}")
    if not url.drivername.startswith("postgresql"):
        print("Not a PostgreSQL URL - nothing to check.")
        return 1
    print(f"CA file  : {settings.database_ca_file or '(none - encrypted, certificate not verified)'}")
    engine = get_engine()
    try:
        async with engine.connect() as conn:
            version = (await conn.execute(text("show server_version"))).scalar()
            ssl_on = (
                await conn.execute(text("select ssl from pg_stat_ssl where pid = pg_backend_pid()"))
            ).scalar()
            tables = (
                await conn.execute(
                    text(
                        "select count(*) from information_schema.tables "
                        "where table_schema = 'public' and table_name in "
                        "('projects','documents','requirements','user_stories','document_images')"
                    )
                )
            ).scalar()
            revision = None
            if (
                await conn.execute(text("select to_regclass('public.alembic_version') is not null"))
            ).scalar():
                revision = (await conn.execute(text("select version_num from alembic_version"))).scalar()
    except Exception as exc:  # noqa: BLE001 - report any connection problem in plain words
        print(f"FAILED   : {type(exc).__name__}: {exc}")
        return 2
    finally:
        await engine.dispose()
    print(f"Server   : PostgreSQL {version}")
    print(f"TLS      : {'encrypted' if ssl_on else 'NOT encrypted'}")
    print(f"Tables   : {tables}/5 core BA Copilot tables present; migration revision: {revision or 'none'}")
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
