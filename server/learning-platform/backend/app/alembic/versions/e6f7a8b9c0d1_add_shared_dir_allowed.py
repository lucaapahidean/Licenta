"""Add shared_dir_allowed flag to assignment

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-06-20 13:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e6f7a8b9c0d1'
down_revision = 'd5e6f7a8b9c0'
branch_labels = None
depends_on = None


def upgrade():
    # Per-assignment toggle controlling whether student workspace pods mount
    # the per-user shared directory. Existing assignments default to True
    # (mounted), matching prior behaviour.
    op.add_column('assignment', sa.Column(
        'shared_dir_allowed',
        sa.Boolean(),
        nullable=False,
        server_default=sa.true(),
    ))
    op.alter_column('assignment', 'shared_dir_allowed', server_default=None)


def downgrade():
    op.drop_column('assignment', 'shared_dir_allowed')
