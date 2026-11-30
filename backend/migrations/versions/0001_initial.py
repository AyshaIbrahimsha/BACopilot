"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-11-26
"""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "001_initial.sql"

TABLES = [
    "audit_events",
    "llm_calls",
    "story_reviews",
    "gaps",
    "test_case_criteria",
    "test_cases",
    "acceptance_criteria",
    "user_stories",
    "requirements",
    "document_sections",
    "documents",
    "jobs",
    "key_sequences",
    "project_members",
    "projects",
    "users",
]


def split_sql(script: str) -> list[str]:
    """Split on top-level semicolons, keeping $$-quoted function/DO bodies intact.
    asyncpg prepares each statement, so a multi-statement string cannot be sent in one call."""
    statements, buf, in_dollar, i = [], [], False, 0
    lines = [ln for ln in script.splitlines() if not ln.lstrip().startswith("--")]
    text = "\n".join(lines)
    while i < len(text):
        if text.startswith("$$", i):
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        ch = text[i]
        if ch == ";" and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def upgrade() -> None:
    bind = op.get_bind()
    for statement in split_sql(SQL_FILE.read_text(encoding="utf-8")):
        bind.exec_driver_sql(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS set_updated_at() CASCADE")
