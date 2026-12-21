"""Discount limits per role, with an owner/manager PIN approval kept on the sale.

Revision ID: 0016
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

SQL = r"""
alter table companies
  add column discount_limit_cashier numeric(5, 2) not null default 10 check (discount_limit_cashier between 0 and 100),
  add column discount_limit_manager numeric(5, 2) not null default 50 check (discount_limit_manager between 0 and 100);
alter table sales
  add column discount_approved_by uuid,
  add column discount_over_limit boolean not null default false,
  add foreign key (company_id, discount_approved_by) references users (company_id, id);
create index sales_discount_checked on sales (company_id, sold_at)
  where discount_approved_by is not null or discount_over_limit;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("""alter table sales drop column if exists discount_approved_by, drop column if exists discount_over_limit;
                  alter table companies drop column if exists discount_limit_cashier,
                                        drop column if exists discount_limit_manager""")
