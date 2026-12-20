"""Product variants: a model (e.g. a frame) with one product row per colour/size, so each has its own stock.

A variant is an ordinary product (sold, stocked, counted, reported like any other) that points at its model with
variant_of. One level only: a model is never itself a variant. The model is not sold or stocked once it has variants.

Revision ID: 0009
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

SQL = r"""
alter table products drop constraint products_name_check;
alter table products add constraint products_name_check check (length(trim(name)) between 1 and 140);
alter table products
  add column variant_of uuid,
  add column variant_color text check (length(trim(variant_color)) between 1 and 30),
  add column variant_size text check (length(trim(variant_size)) between 1 and 20),
  add constraint products_variant_fk foreign key (company_id, variant_of) references products (company_id, id) on delete restrict,
  add constraint products_variant_not_self check (variant_of is null or variant_of <> id),
  add constraint products_variant_fields check (
    (variant_of is null and variant_color is null and variant_size is null)
    or (variant_of is not null and (variant_color is not null or variant_size is not null)));
create index products_variant_of on products (company_id, variant_of) where variant_of is not null;
create unique index products_variant_unique on products (variant_of, lower(coalesce(variant_color, '')), lower(coalesce(variant_size, '')))
  where variant_of is not null;

-- One level only, and a model is never stocked or sold through a recipe.
create function products_variant_guard() returns trigger language plpgsql as $$
begin
  if new.variant_of is not null then
    if exists (select 1 from products m where m.id = new.variant_of and m.variant_of is not null) then
      raise exception 'a variant cannot have variants' using errcode = 'check_violation';
    end if;
    if exists (select 1 from products v where v.variant_of = new.id) then
      raise exception 'a model cannot be a variant' using errcode = 'check_violation';
    end if;
    if exists (select 1 from products m where m.id = new.variant_of and m.tracks_stock) then
      raise exception 'a model does not track stock' using errcode = 'check_violation';
    end if;
  elsif new.tracks_stock and exists (select 1 from products v where v.variant_of = new.id) then
    raise exception 'a model does not track stock' using errcode = 'check_violation';
  end if;
  return new;
end $$;
create trigger products_variant_guard before insert or update of variant_of, tracks_stock on products
  for each row execute function products_variant_guard();
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("drop trigger if exists products_variant_guard on products")
    op.execute("drop function if exists products_variant_guard()")
    op.execute("drop index if exists products_variant_unique")
    op.execute("drop index if exists products_variant_of")
    op.execute("alter table products drop constraint products_variant_fields, drop constraint products_variant_not_self, "
               "drop constraint products_variant_fk, drop column variant_of, drop column variant_color, drop column variant_size")
    op.execute("alter table products drop constraint products_name_check")
    op.execute("alter table products add constraint products_name_check check (length(trim(name)) between 1 and 80)")
