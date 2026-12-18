"""Catalog: categories, products (+ photo), recipes/bundles, per-branch availability and price.

Revision ID: 0002
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UNITS = ("pcs", "cup", "porsi", "botol", "bungkus", "lembar", "kg", "gram", "liter", "ml", "pasang", "set")

SQL = rf"""
create table categories (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  name citext not null check (length(trim(name)) between 1 and 60),
  sort_order integer not null default 0,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (company_id, id),
  unique (company_id, name)
);

create table products (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  category_id uuid,
  name text not null check (length(trim(name)) between 1 and 80),
  sku citext check (sku ~ '^[A-Za-z0-9._/-]{{1,40}}$'),
  price bigint not null default 0 check (price between 0 and 1000000000),  -- Rupiah, integer
  unit text not null default 'pcs' check (unit in ({", ".join(f"'{u}'" for u in UNITS)})),
  tracks_stock boolean not null default false,
  min_stock numeric(14, 3) not null default 0 check (min_stock >= 0),
  emoji text check (length(emoji) <= 16),
  image_version integer not null default 0,     -- 0 = no photo; bumps on every new photo (cache key)
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (company_id, id),
  unique (company_id, sku),
  foreign key (company_id, category_id) references categories (company_id, id) on delete set null (category_id)
);
create index products_company_category on products (company_id, category_id);

-- Photos live in their own table so product lists never load the bytes.
create table product_images (
  company_id uuid not null,
  product_id uuid primary key,
  content_type text not null check (content_type in ('image/jpeg', 'image/png', 'image/webp')),
  data bytea not null check (octet_length(data) <= 307200),   -- 300 KB
  version integer not null,
  foreign key (company_id, product_id) references products (company_id, id) on delete cascade
);

-- A product can consume other products (latte = coffee + milk + cup; glasses package = frame + 2 lenses).
create table recipe_items (
  company_id uuid not null,
  product_id uuid not null,
  component_id uuid not null,
  quantity numeric(14, 3) not null check (quantity > 0),
  primary key (product_id, component_id),
  check (product_id <> component_id),
  foreign key (company_id, product_id) references products (company_id, id) on delete cascade,
  foreign key (company_id, component_id) references products (company_id, id) on delete restrict
);
create index recipe_items_component on recipe_items (company_id, component_id);

-- Per-branch availability and price override (no row = available at the normal price).
create table branch_products (
  company_id uuid not null,
  branch_id uuid not null,
  product_id uuid not null,
  available boolean not null default true,
  price_override bigint check (price_override between 0 and 1000000000),
  primary key (branch_id, product_id),
  foreign key (company_id, branch_id) references branches (company_id, id) on delete cascade,
  foreign key (company_id, product_id) references products (company_id, id) on delete cascade
);
create index branch_products_product on branch_products (company_id, product_id);

"""

TENANT = ("categories", "products", "product_images", "recipe_items", "branch_products")


def upgrade() -> None:
    op.execute(SQL)
    for t in TENANT:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
        op.execute(f"grant select, insert, update, delete on {t} to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists branch_products, recipe_items, product_images, products, categories")
