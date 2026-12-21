"""Staff commission per sale: a rate on each product, worked out and kept on each sale line when it is sold.

Revision ID: 0013
"""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

SQL = r"""
alter table products
  add column commission_type text check (commission_type in ('percent', 'fixed')),
  add column commission_value numeric(12, 2),
  add constraint products_commission check (
    (commission_type is null and commission_value is null)
    or (commission_type = 'percent' and commission_value > 0 and commission_value <= 100)
    or (commission_type = 'fixed' and commission_value > 0 and commission_value <= 1000000000
        and commission_value = trunc(commission_value)));
-- Kept on the line at the time of sale, so changing a rate later never changes what was earned.
alter table sale_lines add column commission bigint not null default 0 check (commission >= 0);
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("alter table sale_lines drop column commission")
    op.execute("alter table products drop constraint products_commission, drop column commission_type, "
               "drop column commission_value")
