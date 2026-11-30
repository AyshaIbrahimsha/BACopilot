"""Create (or top up) the tables of a local SQLite database for development.

PostgreSQL environments use Alembic (`alembic upgrade head`); this helper exists so the app can run
locally without a database server. Idempotent:
- missing tables are created;
- missing *nullable* columns added in newer versions are appended with ALTER TABLE ... ADD COLUMN,
  so an existing local database keeps its data when the app is upgraded.

Usage (from backend/):  python scripts/init_dev_db.py .data/bacopilot.db
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.db.models import Base  # noqa: E402


def main(db_path: str) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    added: list[str] = []
    with engine.begin() as conn:
        insp = inspect(conn)
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                if not col.nullable:
                    raise SystemExit(
                        f"{table.name}.{col.name} is NOT NULL - recreate the dev database (-ResetDb)"
                    )
                conn.execute(
                    text(
                        f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(engine.dialect)}'
                    )
                )
                added.append(f"{table.name}.{col.name}")
    engine.dispose()
    print(
        f"SQLite schema ready: {path.resolve()}" + (f" (added columns: {', '.join(added)})" if added else "")
    )


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".data/bacopilot.db")
