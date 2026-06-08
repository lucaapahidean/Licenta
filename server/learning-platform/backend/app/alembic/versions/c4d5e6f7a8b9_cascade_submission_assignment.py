"""Cascade delete submissions when their assignment is removed

Revision ID: c4d5e6f7a8b9
Revises: b2c3d4e5f6a7
Create Date: 2026-06-08 12:30:00.000000

"""
from alembic import op


revision = 'c4d5e6f7a8b9'
down_revision = 'b2c3d4e5f6a7'
branch_labels = None
depends_on = None


def _existing_fk_name() -> str:
    """Return the current FK constraint name on submission.assignment_id."""
    bind = op.get_bind()
    row = bind.exec_driver_sql(
        """
        SELECT conname
        FROM pg_constraint c
        JOIN pg_class t ON c.conrelid = t.oid
        WHERE t.relname = 'submission'
          AND c.contype = 'f'
          AND 'assignment_id' = ANY (
              SELECT a.attname
              FROM pg_attribute a
              WHERE a.attrelid = t.oid AND a.attnum = ANY (c.conkey)
          )
        LIMIT 1
        """
    ).fetchone()
    if not row:
        raise RuntimeError(
            "No existing FK on submission.assignment_id was found"
        )
    return row[0]


def upgrade():
    fk_name = _existing_fk_name()
    op.drop_constraint(fk_name, 'submission', type_='foreignkey')
    op.create_foreign_key(
        'submission_assignment_id_fkey',
        'submission',
        'assignment',
        ['assignment_id'],
        ['id'],
        ondelete='CASCADE',
    )


def downgrade():
    op.drop_constraint(
        'submission_assignment_id_fkey', 'submission', type_='foreignkey'
    )
    op.create_foreign_key(
        'submission_assignment_id_fkey',
        'submission',
        'assignment',
        ['assignment_id'],
        ['id'],
    )
