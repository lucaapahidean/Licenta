"""Add seb_config_file (uploaded exam .seb) to assignment

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-06-23 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b9c0d1e2f3a4'
down_revision = 'a8b9c0d1e2f3'
branch_labels = None
depends_on = None


def upgrade():
    # The SEB Config Tool's saved .seb that the professor uploads and that
    # students download for launch (so its Config Key matches the pasted key).
    op.add_column(
        'assignment',
        sa.Column('seb_config_file', sa.LargeBinary(), nullable=True),
    )


def downgrade():
    op.drop_column('assignment', 'seb_config_file')
