"""Add Safe Exam Browser fields to assignment

Revision ID: f7a8b9c0d1e2
Revises: e6f7a8b9c0d1
Create Date: 2026-06-20 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f7a8b9c0d1e2'
down_revision = 'e6f7a8b9c0d1'
branch_labels = None
depends_on = None


def upgrade():
    # Per-assignment Safe Exam Browser lockdown. Existing assignments default
    # to not requiring SEB, matching prior behaviour.
    op.add_column('assignment', sa.Column(
        'seb_required',
        sa.Boolean(),
        nullable=False,
        server_default=sa.false(),
    ))
    op.alter_column('assignment', 'seb_required', server_default=None)
    # Keys copy-pasted from the SEB Config Tool, used to verify the
    # X-SafeExamBrowser-* request headers. Nullable — only set when configured.
    op.add_column('assignment', sa.Column(
        'seb_config_key', sa.String(length=200), nullable=True,
    ))
    op.add_column('assignment', sa.Column(
        'seb_browser_exam_keys', sa.Text(), nullable=True,
    ))
    op.add_column('assignment', sa.Column(
        'seb_quit_url', sa.String(length=500), nullable=True,
    ))


def downgrade():
    op.drop_column('assignment', 'seb_quit_url')
    op.drop_column('assignment', 'seb_browser_exam_keys')
    op.drop_column('assignment', 'seb_config_key')
    op.drop_column('assignment', 'seb_required')
