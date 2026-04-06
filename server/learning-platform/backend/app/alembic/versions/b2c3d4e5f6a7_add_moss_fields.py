"""Add MOSS plagiarism check fields

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-04-03 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes


# revision identifiers, used by Alembic.
revision = 'b2c3d4e5f6a7'
down_revision = 'a1b2c3d4e5f6'
branch_labels = None
depends_on = None


def upgrade():
    # Add moss_user_id to user table (professors/admins store their MOSS ID)
    op.add_column('user', sa.Column(
        'moss_user_id',
        sa.Integer(),
        nullable=True,
    ))

    # Add moss_config to assignment table (per-assignment MOSS settings)
    op.add_column('assignment', sa.Column(
        'moss_config',
        sa.JSON(),
        nullable=True,
    ))

    # Add moss_result to assignment table (latest MOSS check result)
    op.add_column('assignment', sa.Column(
        'moss_result',
        sa.JSON(),
        nullable=True,
    ))


def downgrade():
    op.drop_column('assignment', 'moss_result')
    op.drop_column('assignment', 'moss_config')
    op.drop_column('user', 'moss_user_id')
