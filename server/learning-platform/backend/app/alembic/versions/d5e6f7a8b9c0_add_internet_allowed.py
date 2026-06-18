"""Add internet_allowed flag to assignment

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-06-18 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd5e6f7a8b9c0'
down_revision = 'c4d5e6f7a8b9'
branch_labels = None
depends_on = None


def upgrade():
    # Per-assignment toggle controlling whether student workspace pods are
    # allowed to reach the internet. Existing assignments default to True
    # (unrestricted), matching prior behaviour.
    op.add_column('assignment', sa.Column(
        'internet_allowed',
        sa.Boolean(),
        nullable=False,
        server_default=sa.true(),
    ))
    # Drop the server default now that existing rows are populated; the
    # application layer supplies the default for new rows.
    op.alter_column('assignment', 'internet_allowed', server_default=None)


def downgrade():
    op.drop_column('assignment', 'internet_allowed')
