"""Add AI tutor fields to assignment

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-06-30 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c0d1e2f3a4b5'
down_revision = 'b9c0d1e2f3a4'
branch_labels = None
depends_on = None


def upgrade():
    # Per-assignment opt-in for the `ai-learning` Socratic tutor extension in
    # student workspace pods. Existing assignments default to False.
    op.add_column('assignment', sa.Column(
        'ai_tutor_enabled',
        sa.Boolean(),
        nullable=False,
        server_default=sa.false(),
    ))
    # Whether a course-material archive (PDF RAG corpus) has been uploaded for
    # this assignment. Existing assignments default to False.
    op.add_column('assignment', sa.Column(
        'course_materials_uploaded',
        sa.Boolean(),
        nullable=False,
        server_default=sa.false(),
    ))
    # Drop the server defaults now that existing rows are populated; the
    # application layer supplies the default for new rows.
    op.alter_column('assignment', 'ai_tutor_enabled', server_default=None)
    op.alter_column('assignment', 'course_materials_uploaded', server_default=None)


def downgrade():
    op.drop_column('assignment', 'course_materials_uploaded')
    op.drop_column('assignment', 'ai_tutor_enabled')
