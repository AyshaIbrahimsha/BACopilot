"""document_images: pictures (e.g. Figma screens) embedded in source documents; documents.image_count

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-30
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS image_count integer")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS document_images (
            id uuid PRIMARY KEY,
            document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            section_id uuid REFERENCES document_sections(id) ON DELETE SET NULL,
            order_index integer NOT NULL,
            "offset" integer NOT NULL DEFAULT 0,
            page integer,
            content_type varchar(40) NOT NULL,
            width integer NOT NULL,
            height integer NOT NULL,
            size_bytes integer NOT NULL,
            sha256 varchar(64) NOT NULL,
            storage_uri varchar(1024) NOT NULL,
            alt_text varchar(500) NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_document_images_document_id ON document_images (document_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_document_images_section_id ON document_images (section_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS document_images")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS image_count")
