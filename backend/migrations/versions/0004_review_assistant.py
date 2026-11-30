"""story_reviews.findings / clarification_questions: AI requirements review assistant

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-27
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE story_reviews ADD COLUMN IF NOT EXISTS findings jsonb")
    op.execute("ALTER TABLE story_reviews ADD COLUMN IF NOT EXISTS clarification_questions jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE story_reviews DROP COLUMN IF EXISTS clarification_questions")
    op.execute("ALTER TABLE story_reviews DROP COLUMN IF EXISTS findings")
