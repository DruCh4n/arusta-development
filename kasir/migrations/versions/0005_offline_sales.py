"""Offline POS: the temporary receipt number printed while offline, and an index for flagged sales.

Revision ID: 0005
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("alter table sales add column offline_ref text check (length(offline_ref) <= 40)")
    op.execute("create index sales_flagged on sales (company_id, sold_at desc) where price_mismatch")


def downgrade() -> None:
    op.execute("drop index if exists sales_flagged")
    op.execute("alter table sales drop column if exists offline_ref")
