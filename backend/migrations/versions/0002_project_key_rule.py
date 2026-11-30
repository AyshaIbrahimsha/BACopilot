"""project key: 2-8 letters and/or digits

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-26
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fails loudly if an existing key is longer than 8 characters or contains other symbols -
    # rename such projects first (none exist before this release).
    op.execute("ALTER TABLE projects DROP CONSTRAINT IF EXISTS projects_key_check")
    op.execute("ALTER TABLE projects ADD CONSTRAINT projects_key_check CHECK (key ~ '^[A-Z0-9]{2,8}$')")


def downgrade() -> None:
    op.execute("ALTER TABLE projects DROP CONSTRAINT IF EXISTS projects_key_check")
    op.execute("ALTER TABLE projects ADD CONSTRAINT projects_key_check CHECK (key ~ '^[A-Z][A-Z0-9]{1,9}$')")
